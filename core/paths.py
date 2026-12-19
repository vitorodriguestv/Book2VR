"""Portable folder paths for Book2VR."""
import os
import sys

IS_WIN = sys.platform == "win32"
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(APP, "assets")
BIN = os.path.join(APP, "bin")
OCR_MODELS_DIR = os.path.join(BIN, "ocr")
TESSERACT_DIR = os.path.join(BIN, "tesseract")
TESSDATA_DIR = os.path.join(TESSERACT_DIR, "tessdata")
SUMATRA_DIR = os.path.join(BIN, "sumatrapdf")
CALIBRE_DIR = os.path.join(BIN, "calibre")
CACHE = os.path.join(APP, "cache")
PREVIEW_CACHE = os.path.join(CACHE, "previews")
LOGS = os.path.join(APP, "logs")
DB_PATH = os.path.join(APP, "app_data.db")

DEFAULT_OUTPUT_DIR = os.path.join(os.path.expanduser("~"), "Documents", "Book2VR")


def asset(name):
    return os.path.join(ASSETS, name)


def exe(name):
    return name + ".exe" if IS_WIN else name


def ensure_dirs():
    for d in (BIN, OCR_MODELS_DIR, TESSERACT_DIR, TESSDATA_DIR, SUMATRA_DIR, CALIBRE_DIR, CACHE, PREVIEW_CACHE, LOGS):
        os.makedirs(d, exist_ok=True)
