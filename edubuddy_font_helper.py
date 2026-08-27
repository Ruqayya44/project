"""EduBuddy Font Helper - inspect and safely export installed TTF/OTF fonts."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Queue
from typing import Callable, Optional

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

try:
    from fontTools.ttLib import TTCollection, TTFont, TTLibError
except ImportError as exc:  # Clear startup help instead of a traceback.
    raise SystemExit("fontTools is required. Run: pip install -r requirements.txt") from exc


STYLE_OPTIONS = ("Regular", "Bold", "Italic", "Bold Italic")
STYLE_KEYS = {name: number for number, name in enumerate(STYLE_OPTIONS)}


def normalize_family(value: str) -> str:
    """Normalize only whitespace and casing, matching EduBuddy's identity rules."""
    return " ".join(value.strip().split()).casefold()


def normalize_style(subfamily: str) -> str:
    """Map OpenType style wording to EduBuddy's four style keys."""
    text = " ".join(subfamily.casefold().replace("-", " ").split())
    italic = "italic" in text or "oblique" in text
    bold = any(word in text for word in ("bold", "semibold", "semi bold", "demibold", "demi bold"))
    if bold and italic:
        return "Bold Italic"
    if bold:
        return "Bold"
    if italic:
        return "Italic"
    return "Regular"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class FontMetadata:
    family: str
    original_style: str
    edubuddy_style: str
    full_name: str
    postscript_name: str
    version: str
    path: Path
    collection_index: Optional[int] = None

    @property
    def location(self) -> str:
        return str(self.path.parent)


class FontMetadataReader:
    """Reads OpenType metadata, including every face in a TrueType collection."""

    NAME_IDS = {"family": (16, 1), "style": (17, 2), "full": (4,), "postscript": (6,), "version": (5,)}

    @staticmethod
    def _name(font: TTFont, ids: tuple[int, ...]) -> str:
        table = font.get("name")
        if table is None:
            return ""
        for name_id in ids:
            matches = [record for record in table.names if record.nameID == name_id]
            # Prefer English Windows Unicode names, then any decodable name.
            matches.sort(key=lambda r: (not (r.platformID == 3 and r.langID in (0x0409, 0)), r.platformID))
            for record in matches:
                try:
                    value = record.toUnicode().strip()
                    if value:
                        return value
                except Exception:
                    continue
        return ""

    def _metadata(self, font: TTFont, path: Path, collection_index: Optional[int] = None) -> FontMetadata:
        family = self._name(font, self.NAME_IDS["family"])
        style = self._name(font, self.NAME_IDS["style"]) or "Regular"
        full_name = self._name(font, self.NAME_IDS["full"]) or family
        if not family:
            raise ValueError("the OpenType name table does not contain a font family")
        return FontMetadata(
            family=family,
            original_style=style,
            edubuddy_style=normalize_style(style),
            full_name=full_name,
            postscript_name=self._name(font, self.NAME_IDS["postscript"]),
            version=self._name(font, self.NAME_IDS["version"]),
            path=path,
            collection_index=collection_index,
        )

    def read(self, path: Path) -> FontMetadata:
        """Read a standalone font, or the first face of a collection."""
        return self.read_all(path)[0]

    def read_all(self, path: Path) -> list[FontMetadata]:
        if path.suffix.casefold() == ".ttc":
            collection = TTCollection(str(path), lazy=True)
            try:
                return [self._metadata(font, path, index) for index, font in enumerate(collection.fonts)]
            finally:
                collection.close()
        font = TTFont(str(path), lazy=True)
        try:
            return [self._metadata(font, path)]
        finally:
            font.close()


class FontScanner:
    def __init__(self) -> None:
        self.reader = FontMetadataReader()

    @staticmethod
    def locations() -> list[Path]:
        local = os.environ.get("LOCALAPPDATA", "")
        return [Path(os.environ.get("WINDIR", r"C:\\Windows")) / "Fonts", Path(local) / "Microsoft" / "Windows" / "Fonts"]

    def scan(self, report_error: Callable[[str], None]) -> list[FontMetadata]:
        fonts: list[FontMetadata] = []
        seen: set[Path] = set()
        for folder in self.locations():
            if not folder.is_dir():
                continue
            try:
                candidates = list(folder.glob("*.ttf")) + list(folder.glob("*.otf")) + list(folder.glob("*.ttc"))
            except OSError as exc:
                report_error(f"Cannot read {folder}: {exc}")
                continue
            for path in candidates:
                resolved = path.resolve()
                if resolved in seen:
                    continue
                seen.add(resolved)
                try:
                    fonts.extend(self.reader.read_all(path))
                except (OSError, TTLibError, ValueError) as exc:
                    report_error(f"Skipped {path.name}: {exc}")
                except Exception as exc:
                    report_error(f"Skipped {path.name}: unexpected error ({exc})")
        return sorted(fonts, key=lambda item: (normalize_family(item.family), STYLE_KEYS[item.edubuddy_style], item.full_name.casefold(), item.collection_index or 0))


class FontExporter:
    @staticmethod
    def default_folder() -> Path:
        return Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop" / "EduBuddyFonts"

    def export(self, font: FontMetadata) -> tuple[Path, bool]:
        destination_dir = self.default_folder()
        destination_dir.mkdir(parents=True, exist_ok=True)
        target = destination_dir / font.path.name
        source_hash = sha256(font.path)
        if target.exists():
            if target.is_file() and sha256(target) == source_hash:
                return target, True
            stem, suffix = font.path.stem, font.path.suffix
            index = 2
            while target.exists():
                target = destination_dir / f"{stem}_{index}{suffix}"
                index += 1
            # A collision-safe name was selected; copy2 leaves the source untouched.
        shutil.copy2(font.path, target)
        return target, False


class EduBuddyFontHelperApp(ttk.Frame):
    def __init__(self, root: tk.Tk) -> None:
        super().__init__(root, padding=14)
        self.root = root
        self.fonts: list[FontMetadata] = []
        self.visible_fonts: list[FontMetadata] = []
        self.events: Queue[tuple[str, object]] = Queue()
        self.selected: Optional[FontMetadata] = None
        self.scanning = False
        self._build_ui()
        self.pack(fill="both", expand=True)
        self.refresh_fonts()

    def _build_ui(self) -> None:
        self.root.title("EduBuddy Font Helper")
        self.root.minsize(950, 650)
        ttk.Label(self, text="EduBuddy Font Helper", font=("Segoe UI", 16, "bold")).pack(anchor="w")
        ttk.Label(self, text="Find and export installed fonts for template matching").pack(anchor="w", pady=(0, 10))

        required = ttk.LabelFrame(self, text="Required Font", padding=10)
        required.pack(fill="x")
        self.family_var = tk.StringVar()
        self.style_var = tk.StringVar(value="Regular")
        ttk.Label(required, text="Family:").grid(row=0, column=0, sticky="w")
        ttk.Entry(required, textvariable=self.family_var, width=38).grid(row=0, column=1, sticky="ew", padx=(6, 16))
        ttk.Label(required, text="Style:").grid(row=0, column=2, sticky="w")
        ttk.Combobox(required, textvariable=self.style_var, values=STYLE_OPTIONS, state="readonly", width=14).grid(row=0, column=3, sticky="w", padx=6)
        ttk.Button(required, text="Find Exact Match", command=self.find_exact_match).grid(row=0, column=4, padx=(16, 5))
        self.refresh_button = ttk.Button(required, text="Refresh Installed Fonts", command=self.refresh_fonts)
        self.refresh_button.grid(row=0, column=5)
        required.columnconfigure(1, weight=1)

        search = ttk.Frame(self)
        search.pack(fill="x", pady=(12, 4))
        ttk.Label(search, text="Search installed fonts:").pack(side="left")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self.apply_filter())
        ttk.Entry(search, textvariable=self.search_var, width=50).pack(side="left", padx=8, fill="x", expand=True)
        self.status_var = tk.StringVar(value="Ready")
        ttk.Label(search, textvariable=self.status_var).pack(side="right")

        table_frame = ttk.Frame(self)
        table_frame.pack(fill="both", expand=True)
        columns = ("family", "style", "full", "file", "location", "match")
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="browse", height=13)
        for key, title, width in (("family", "Family", 160), ("style", "Style", 105), ("full", "Full Name", 180), ("file", "File Name", 145), ("location", "Location", 210), ("match", "Match", 90)):
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, minwidth=70, stretch=key in ("full", "location"))
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.tree.bind("<Double-1>", self.on_select)

        details = ttk.LabelFrame(self, text="Selected Font", padding=10)
        details.pack(fill="x", pady=(10, 0))
        self.details_var = tk.StringVar(value="Select an installed font to view its internal metadata.")
        ttk.Label(details, textvariable=self.details_var, justify="left").grid(row=0, column=0, columnspan=4, sticky="w")
        self.export_button = ttk.Button(details, text="Export Selected Font", command=self.export_selected, state="disabled")
        self.export_button.grid(row=1, column=0, pady=(9, 0), sticky="w")
        ttk.Button(details, text="Inspect Font File", command=self.inspect_font_file).grid(row=1, column=1, padx=8, pady=(9, 0))
        ttk.Button(details, text="Open Source Folder", command=self.open_source_folder).grid(row=1, column=2, pady=(9, 0))
        ttk.Button(details, text="Open Export Folder", command=self.open_export_folder).grid(row=1, column=3, padx=8, pady=(9, 0))
        ttk.Label(self, text="Only export and upload fonts that your organization is licensed to use.", foreground="#555555").pack(anchor="w", pady=(8, 0))

    def refresh_fonts(self) -> None:
        if self.scanning:
            return
        self.scanning = True
        self.refresh_button.configure(state="disabled")
        self.status_var.set("Scanning installed fonts...")
        self.tree.delete(*self.tree.get_children())
        def worker() -> None:
            errors: list[str] = []
            fonts = FontScanner().scan(errors.append)
            self.events.put(("scan_complete", (fonts, errors)))
        threading.Thread(target=worker, daemon=True).start()
        self.root.after(100, self.process_events)

    def process_events(self) -> None:
        try:
            kind, payload = self.events.get_nowait()
        except Empty:
            if self.scanning:
                self.root.after(100, self.process_events)
            return
        if kind == "scan_complete":
            self.fonts, errors = payload  # type: ignore[misc]
            self.scanning = False
            self.refresh_button.configure(state="normal")
            self.apply_filter()
            self.status_var.set(f"{len(self.fonts)} fonts found." + (f" {len(errors)} skipped." if errors else ""))
        if self.scanning:
            self.root.after(100, self.process_events)

    def match_label(self, font: FontMetadata) -> str:
        required = normalize_family(self.family_var.get())
        return "Exact" if required and required == normalize_family(font.family) and self.style_var.get() == font.edubuddy_style else ""

    def apply_filter(self) -> None:
        needle = normalize_family(self.search_var.get())
        self.visible_fonts = [font for font in self.fonts if not needle or needle in normalize_family(" ".join((font.family, font.original_style, font.full_name, font.path.name)))]
        self.selected = None
        self.export_button.configure(state="disabled")
        self.details_var.set("Select an installed font to view its internal metadata.")
        self.tree.delete(*self.tree.get_children())
        for index, font in enumerate(self.visible_fonts):
            self.tree.insert("", "end", iid=str(index), values=(font.family, font.original_style, font.full_name, font.path.name, font.location, self.match_label(font)))

    def on_select(self, _event: object = None) -> None:
        picked = self.tree.selection()
        if not picked:
            return
        self.selected = self.visible_fonts[int(picked[0])]
        self.show_details(self.selected)

    def show_details(self, font: FontMetadata, heading: str = "") -> None:
        digest = ""
        try:
            digest = sha256(font.path)
        except OSError:
            digest = "Unavailable"
        prefix = f"{heading}\n" if heading else ""
        face = f"\nCollection face: {font.collection_index + 1}" if font.collection_index is not None else ""
        self.details_var.set(prefix + f"Family: {font.family}\nOriginal Style: {font.original_style}\nEduBuddy Style: {font.edubuddy_style}\nFull Name: {font.full_name}\nPostScript Name: {font.postscript_name or 'Unavailable'}\nVersion: {font.version or 'Unavailable'}\nFile: {font.path}{face}\nSHA-256: {digest}")
        self.export_button.configure(state="normal")

    def find_exact_match(self) -> None:
        family = normalize_family(self.family_var.get())
        style = self.style_var.get()
        if not family:
            messagebox.showwarning("Required family", "Enter the required font family first.")
            return
        exact = [font for font in self.fonts if normalize_family(font.family) == family and font.edubuddy_style == style]
        family_matches = [font for font in self.fonts if normalize_family(font.family) == family]
        # Always display the family that was checked.  This prevents stale search
        # results (for example, Mangal) from being shown beside a Monotype Corsiva result.
        self.search_var.set(self.family_var.get().strip())
        if exact:
            self.selected = exact[0]
            self.show_details(exact[0], f"✓ Exact installed EduBuddy match found: {exact[0].family} / {style}")
            messagebox.showinfo("Exact installed font found", f"{exact[0].family} / {style}\n\nSource:\n{exact[0].path}\n\nOriginal font style: {exact[0].original_style}")
        elif family_matches:
            found = ", ".join(f"{font.family} / {font.original_style}" for font in family_matches)
            messagebox.showwarning("Required style not installed", f"Family found, but the required style is not installed.\n\nRequired: {self.family_var.get().strip()} / {style}\nFound: {found}")
        else:
            messagebox.showerror("Font not installed", f"Required font is not installed on this computer.\n\nRequired: {self.family_var.get().strip()} / {style}")

    def export_selected(self) -> None:
        if not self.selected:
            return
        try:
            saved, reused = FontExporter().export(self.selected)
        except OSError as exc:
            messagebox.showerror("Export failed", f"The font could not be exported.\n\n{exc}")
            return
        message = ("The identical file already exists and was reused." if reused else "✓ Font exported successfully.")
        messagebox.showinfo("EduBuddy font export", f"{message}\n\nFamily: {self.selected.family}\nStyle: {self.selected.edubuddy_style}\n\nSaved to:\n{saved}\n\nYou can now select this file in:\nEduBuddy → Missing Font → Choose Font")

    def inspect_font_file(self) -> None:
        selected = filedialog.askopenfilename(title="Inspect font file", filetypes=[("Font files", "*.ttf *.otf *.ttc"), ("TrueType fonts", "*.ttf"), ("OpenType fonts", "*.otf"), ("TrueType collections", "*.ttc")])
        if not selected:
            return
        try:
            font = FontMetadataReader().read(Path(selected))
        except (OSError, TTLibError, ValueError) as exc:
            messagebox.showerror("Cannot inspect font", f"This file is not a readable TTF, OTF, or TTC font.\n\n{exc}")
            return
        required = normalize_family(self.family_var.get())
        same = bool(required) and required == normalize_family(font.family) and self.style_var.get() == font.edubuddy_style
        result = "✓ Font matches the required EduBuddy family and style." if same else "✗ Font does not match the required EduBuddy family and style."
        self.selected = font
        self.show_details(font, result)
        messagebox.showinfo("Font file inspection", f"{result}\n\nRequired: {self.family_var.get().strip() or '(not entered)'} / {self.style_var.get()}\nSelected: {font.family} / {font.edubuddy_style}\nOriginal Style: {font.original_style}")

    def open_folder(self, folder: Path) -> None:
        if not folder.exists():
            messagebox.showinfo("Folder unavailable", f"The folder does not exist yet:\n{folder}")
            return
        try:
            if sys.platform == "win32":
                os.startfile(str(folder))  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except OSError as exc:
            messagebox.showerror("Cannot open folder", str(exc))

    def open_source_folder(self) -> None:
        if not self.selected:
            messagebox.showinfo("No selected font", "Select or inspect a font first.")
            return
        self.open_folder(self.selected.path.parent)

    def open_export_folder(self) -> None:
        folder = FontExporter.default_folder()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror("Cannot create export folder", str(exc))
            return
        self.open_folder(folder)


def main() -> None:
    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista")
    except tk.TclError:
        pass
    EduBuddyFontHelperApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
