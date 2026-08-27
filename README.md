# EduBuddy Font Helper

EduBuddy Font Helper is a small read-only Windows desktop utility for locating installed `.ttf` and `.otf` files, reading their real OpenType metadata, and copying a selected font into a normal folder for EduBuddy's **Upload Missing Font** flow.

It does not modify EduBuddy, install or delete fonts, edit the Windows Registry, download fonts, or require administrator privileges. Only an explicit export copies a font file. Export only fonts your organization is licensed to use.

## Setup and run

1. Install Python 3.11 or later from [python.org](https://www.python.org/downloads/windows/). Choose **Add Python to PATH** during setup.
2. In this folder, install the single dependency:

   ```powershell
   pip install -r requirements.txt
   ```

3. Start the app:

   ```powershell
   python edubuddy_font_helper.py
   ```

4. Enter the required family and one of the four EduBuddy styles: Regular, Bold, Italic, or Bold Italic.
5. Click **Find Exact Match**, select the matching entry, and click **Export Selected Font**.
6. The copied file is placed in `Desktop\EduBuddyFonts`.
7. Open EduBuddy, choose **Missing Font**, choose the exported `.ttf` or `.otf` file, and upload it.
8. EduBuddy validates the file again before registering it; this helper is only a local aid.

## What it scans and reads

The app scans these locations, when present:

- `C:\Windows\Fonts`
- `%LOCALAPPDATA%\Microsoft\Windows\Fonts`

It scans `.ttf`, `.otf`, and `.ttc` files. For TrueType collections, each internal face is listed independently (for example, the regular Cambria face inside `cambria.ttc`). It reads OpenType name-table metadata: family, original subfamily/style, full name, PostScript name, version, and physical path. Filename text is shown only for reference and is never used as the font identity.

Exact matching trims/collapses family whitespace and compares family case-insensitively. It does not remove words: `Calibri Light` and `Calibri` remain distinct. Styles are deterministically converted to the EduBuddy key (Regular=0, Bold=1, Italic=2, Bold Italic=3); the original style is always displayed, so for example `SemiBold` is not presented as literal `Bold` metadata.

## Export behavior

Export preserves the font bytes and extension. If the same filename already exists, the app compares SHA-256 hashes: identical files are reused; different files are saved safely as `name_2.ttf`, `name_3.ttf`, and so on. Existing files are never overwritten silently.

## File inspection and limitations

**Inspect Font File** checks any chosen `.ttf` or `.otf` against the current required family/style and gives a clear match or mismatch result. Corrupt or non-font files produce a friendly error. Unreadable/malformed installed fonts are skipped without stopping the scan.

When a selected font belongs to a TrueType collection (`.ttc`), the full collection is copied unchanged and its selected face number is shown in the details panel. The receiving application must support `.ttc` files.

## Optional standalone EXE

The Python version is the supported development path. To package it after testing:

```powershell
pip install pyinstaller
pyinstaller --onefile --windowed --name "EduBuddy Font Helper" edubuddy_font_helper.py
```

The executable will be written to the `dist` folder.
