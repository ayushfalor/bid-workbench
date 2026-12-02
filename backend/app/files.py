"""File helpers: detect what a file is, and give agents a path on local disk."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from .storage import extension, get_store, sha256

ALLOWED = {".xlsx": "excel", ".xlsm": "excel", ".pdf": "pdf"}
SOLAR_WORDS = ("solar", "module", "irradia", "inverter", "/wp", "wp)", "ghi", "dc capacity", "pv ")
WIND_WORDS = ("wind", "turbine", "wtg", "hub height", "rotor")
MAX_TEXT_CELLS = 4000  # enough to see every label; the whole sheet would be slow on a big model


def detect_kind(filename: str, content: bytes) -> str:
    """workbook (a bid model), history (auction results) or tender (a PDF)."""
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED:
        raise ValueError(f"Unsupported file type '{ext}'. Upload .xlsx, .xlsm or .pdf")
    if ext == ".pdf":
        if not content.lstrip().startswith(b"%PDF"):
            raise ValueError(
                f"'{filename}' is not a PDF inside, whatever its name says. Export the tender as a PDF and try again"
            )
        return "tender"
    path = materialize(sha256(content), ext, content)
    try:
        wb = load_workbook(path, read_only=True)
    except (zipfile.BadZipFile, InvalidFileException, KeyError, OSError) as exc:
        raise ValueError(
            f"'{filename}' is not an Excel workbook inside, whatever its name says. Save it as .xlsx and try again"
        ) from exc
    names = {n.lower() for n in wb.sheetnames}
    wb.close()
    lowered = filename.lower()
    if {"tenders", "bids"} <= names or "auction" in lowered or "history" in lowered:
        return "history"
    return "workbook"


def materialize(sha: str, ext: str, content: bytes | None = None) -> str:
    """The stored file's path in the file store, written first if the bytes are given (D-014)."""
    store = get_store()
    if content is not None:
        store.put(content, ext)
    path = store.path(sha, ext)
    if not path.is_file():
        raise FileNotFoundError(f"{path} is not in the file store; upload the file again")
    return str(path)


def document_path(doc: Any) -> str:
    """The on-disk file for a documents row, the one every agent and tool reads."""
    return materialize(doc.sha256, extension(doc.filename))


def detect_technology(path: str) -> str:
    """solar, wind or renewable, from the words in the model's own labels. Never from the file name."""
    wb = load_workbook(path, read_only=True)
    seen, solar, wind = 0, 0, 0
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            for cell in row:
                if not isinstance(cell, str):
                    continue
                text = cell.lower()
                solar += sum(w in text for w in SOLAR_WORDS)
                wind += sum(w in text for w in WIND_WORDS)
                seen += 1
                if seen >= MAX_TEXT_CELLS:
                    break
            if seen >= MAX_TEXT_CELLS:
                break
    wb.close()
    if solar == wind:
        return "renewable"
    return "solar" if solar > wind else "wind"
