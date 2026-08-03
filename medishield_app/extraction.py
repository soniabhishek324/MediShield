"""Local text extraction for text PDFs, scanned PDFs, and image uploads."""
from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from threading import Lock


@dataclass(frozen=True)
class ExtractionResult:
    text: str
    method: str
    pages: int
    warning: str | None = None


_ocr_reader = None
_ocr_lock = Lock()


def _reader():
    """Start the local EasyOCR model once; no claim document leaves this machine."""
    global _ocr_reader
    with _ocr_lock:
        if _ocr_reader is None:
            import easyocr

            _ocr_reader = easyocr.Reader(["en"], gpu=False, verbose=False)
    return _ocr_reader


def _ocr_image(image) -> str:
    import numpy as np

    parts = _reader().readtext(np.array(image.convert("RGB")), detail=0, paragraph=True)
    return "\n".join(part.strip() for part in parts if part and part.strip())


def _image_text(body: bytes) -> ExtractionResult:
    from PIL import Image

    image = Image.open(BytesIO(body))
    text = _ocr_image(image)
    return ExtractionResult(text=text, method="EasyOCR image extraction", pages=1)


def _pdf_text(body: bytes) -> ExtractionResult:
    import fitz
    from PIL import Image

    document = fitz.open(stream=body, filetype="pdf")
    try:
        embedded = "\n".join(page.get_text("text") for page in document)
        if len(embedded.strip()) >= 30:
            return ExtractionResult(text=embedded, method="PyMuPDF embedded-text extraction", pages=len(document))

        pages: list[str] = []
        # Service dates and patient identity are normally on the first pages; cap OCR work for responsive intake.
        for page_index in range(min(len(document), 3)):
            page = document[page_index]
            pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
            image = Image.open(BytesIO(pixmap.tobytes("png")))
            pages.append(_ocr_image(image))
        return ExtractionResult(text="\n".join(pages), method="EasyOCR scanned-PDF extraction", pages=len(document))
    finally:
        document.close()


def extract_document_text(filename: str, body: bytes) -> ExtractionResult:
    """Extract useful text before workflow classification and date matching."""
    suffix = Path(filename).suffix.lower()
    if suffix == ".txt":
        return ExtractionResult(text=body.decode("utf-8", errors="ignore"), method="UTF-8 text extraction", pages=1)
    try:
        if suffix == ".pdf":
            return _pdf_text(body)
        if suffix in {".png", ".jpg", ".jpeg"}:
            return _image_text(body)
    except Exception as error:  # Preserve the document in the review queue even if OCR is unavailable.
        return ExtractionResult(
            text="",
            method="Extraction unavailable",
            pages=0,
            warning=f"Local OCR could not read this document: {error.__class__.__name__}",
        )
    return ExtractionResult(text="", method="Unsupported extraction format", pages=0)
