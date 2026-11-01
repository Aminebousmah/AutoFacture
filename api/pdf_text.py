"""Read the invoice text: native first, OCR when the PDF is a scan."""

from __future__ import annotations

import io
from dataclasses import dataclass

import pdfplumber
import pypdfium2
import pytesseract

MIN_NATIVE_CHARS = 40
OCR_SCALE = 300 / 72  # 300 dpi


@dataclass(frozen=True)
class PdfText:
    text: str
    method: str  # "native" or "ocr"


def native_text(pdf_bytes: bytes) -> str:
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages).strip()


def ocr_text(pdf_bytes: bytes, language: str = "fra") -> str:
    document = pypdfium2.PdfDocument(pdf_bytes)
    pages = []
    for page in document:
        image = page.render(scale=OCR_SCALE).to_pil()
        pages.append(pytesseract.image_to_string(image, lang=language))
    return "\n".join(pages).strip()


def read_pdf(pdf_bytes: bytes) -> PdfText:
    text = native_text(pdf_bytes)
    if len(text) >= MIN_NATIVE_CHARS:
        return PdfText(text, "native")
    return PdfText(ocr_text(pdf_bytes), "ocr")


def ocr_available() -> bool:
    try:
        pytesseract.get_tesseract_version()
    except (pytesseract.TesseractNotFoundError, OSError):
        return False
    return True
