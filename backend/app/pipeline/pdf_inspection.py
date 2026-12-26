"""Open a PDF and decide whether its text can be read, without parsing transactions."""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pdfplumber
from pdfminer.pdfdocument import PDFPasswordIncorrect

from app.enums import ErrorReason

MIN_TEXT_CHARS = 25  # below this a page has no usable text, perhaps only a page number


@dataclass(frozen=True)
class PdfInspection:
    page_count: int | None = None
    problem: ErrorReason | None = None
    image_only_pages: list[int] = field(default_factory=list)


def password_in_name(name: str) -> str:
    """From "..._password_<password>.pdf" or "..._pass_<password>.pdf", or empty."""
    match = re.search(r"pass(?:word)?[ _:=-]+(\S.*?)\s*\.pdf$", name, re.IGNORECASE)
    return match.group(1) if match else ""


def inspect_pdf(path: Path, password: str = "") -> PdfInspection:
    try:
        with pdfplumber.open(path, password=password) as pdf:
            return _inspect_pages(pdf.pages)
    except Exception as exc:  # pdfminer raises many unrelated types on malformed files
        if _is_password_error(exc):
            return PdfInspection(problem=ErrorReason.PASSWORD_PROTECTED)
        return PdfInspection(problem=ErrorReason.UNREADABLE_PDF)


# Tools that people use to edit, merge or print a PDF. Banks' own systems do not use them.
OTHER_SOFTWARE = re.compile(
    r"ilovepdf|skia/pdf|smallpdf|sejda|pdf24|pdfescape|foxit|nitro|canva|photoshop|illustrator"
    r"|microsoft|wps|libreoffice|quartz|camscanner|adobe scan",
    re.I,
)


def made_by_other_software(path: Path, password: str = "") -> bool:
    """Whether the file says that something other than a bank's system wrote it, or says nothing."""
    try:
        with pdfplumber.open(path, password=password) as pdf:
            maker = " ".join(str(pdf.metadata.get(key, "")) for key in ("Creator", "Producer"))
    except Exception:  # pdfminer raises many unrelated types on malformed files
        return False
    return not maker.strip() or bool(OTHER_SOFTWARE.search(maker))


def _inspect_pages(pages: list[Any]) -> PdfInspection:
    text_pages = 0
    image_only: list[int] = []
    for number, page in enumerate(pages, start=1):
        if sum(1 for char in page.chars if char["text"].strip()) >= MIN_TEXT_CHARS:
            text_pages += 1
        elif page.images:
            image_only.append(number)
        page.close()
    return PdfInspection(
        page_count=len(pages),
        problem=_problem(len(pages), text_pages, len(image_only)),
        image_only_pages=image_only,
    )


def _problem(page_count: int, text_pages: int, image_only: int) -> ErrorReason | None:
    if page_count == 0 or (text_pages == 0 and image_only == 0):
        return ErrorReason.EMPTY_PDF
    if image_only >= text_pages:
        return ErrorReason.SCANNED_PDF
    return None


def _is_password_error(exc: BaseException) -> bool:
    # pdfplumber wraps the pdfminer error as the first argument of its own exception.
    causes = [exc, exc.__cause__, exc.__context__, *exc.args]
    return any(isinstance(cause, PDFPasswordIncorrect) for cause in causes)
