"""Small synthetic PDFs. No real statement is ever used in tests."""

import io
from datetime import date

from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas


def make_pdf(pages: str = "t", password: str | None = None, tag: str = "A") -> bytes:
    """One page per letter: t = a tiny statement, s = scanned image, b = blank."""
    buffer = io.BytesIO()
    canvas = Canvas(buffer, encrypt=password)
    for number, kind in enumerate(pages, start=1):
        if kind == "t":
            _draw_statement(canvas, number, tag)
        elif kind == "s":
            canvas.drawImage(ImageReader(Image.new("RGB", (60, 80), "grey")), 0, 0, 595, 842)
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def _draw_statement(canvas: Canvas, number: int, tag: str) -> None:
    account = 99000000000 + sum(map(ord, tag))
    canvas.drawString(50, 800, f"SYNTHETIC BANK   Account No: {account}")
    headings = ("Date", "Narration", "Debit", "Credit", "Balance")
    for x, text in zip((50, 150, 330, 400, 480), headings, strict=True):
        canvas.drawString(x, 760, text)
    canvas.drawString(50, 740, f"{date.today():%d/%m/%Y}")
    canvas.drawString(150, 740, "TEST SALARY")
    canvas.drawString(400, 740, "100.00")
    canvas.drawString(480, 740, f"{number}00.00")
