# Book2VR

Convert **PDF**, **EPUB** and **MOBI / AZW / AZW3** books into clean **Markdown** (Obsidian flavour) on your own PC. No AI, no cloud, no account.

![Book2VR](docs/screenshot.png)

## Features
- **Workspace:** add files or whole folders, filter by title or path, inspect a book before you convert.
- **Live Preview:** the original book (SumatraPDF) next to the Markdown result, with a conversion report.
- **OCR for scanned pages** with a portable RapidOCR engine (Latin PP-OCRv5).
- Options for figures, front matter, splitting by chapter and picking chapters.
- **Queue** with progress, **History** and a **Log** tab.
- Presets, for example "Obsidian Book (single file)".

## Run it
Windows, Python 3.14.
1. Double-click `Launch.bat`. The first run creates a `.venv` and installs the packages (`Setup.bat`).
2. The portable tools (Pandoc, SumatraPDF, OCR models) are downloaded by the app on first start.
3. Optional: run `Create_Shortcut.bat` for shortcuts. Problems? Run `Launch_Debug.bat`.
4. The old window: `Launch_Classic.bat`.

Built with PySide6, PyMuPDF, pymupdf4llm, mobi, Pillow and RapidOCR.

## Data
The database, cache, logs and downloaded tools stay in the app folder and are ignored by git.

## Licence
MIT
