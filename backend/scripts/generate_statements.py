"""Make synthetic statement PDFs for testing. Every name and number is invented.

uv run python -m scripts.generate_statements [output folder]
"""

import io
import random
import sys
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

LAYOUTS = ("sbi", "hdfc", "icici", "generic", "aa")


@dataclass(frozen=True)
class Entry:
    day: date
    text: str
    amount: int  # paise, negative for a debit
    balance: int


def make_entries(months: int = 6, end: date | None = None, seed: int = 1) -> list[Entry]:
    """Whole months ending with the month before `end`: salary, EMI, a number-only debit, etc."""
    rng = random.Random(seed)
    last = (end or date.today()).replace(day=1) - timedelta(days=1)
    planned: list[tuple[date, str, int]] = []
    for back in range(months - 1, -1, -1):
        index = last.year * 12 + last.month - 1 - back
        year, month = index // 12, index % 12 + 1
        ref = 600000000000 + index * 1000

        def on(day: int, year: int = year, month: int = month) -> date:
            return date(year, month, min(day, monthrange(year, month)[1]))

        planned += [
            (on(1), f"NEFT CR-TEST0000001-ACME WIDGETS LTD-SALARY-{ref}", 5000000),
            (
                on(3),
                f"UPI/DR/{ref + 1}/RAVI STORES/TEST/ravi@test/Paym",
                -rng.randint(500, 3000) * 100,
            ),
            (on(5), f"ACH D- DEMO FINANCE LTD-EMI-{ref + 2}", -850000),
            (on(7), "00458812", -120000),
            (on(9), f"ATM WDL TEST CITY {ref + 3}", -rng.randint(2, 6) * 100000),
            (on(12), f"UPI/DR/{ref + 4}/SWIGGY/TEST/swiggy@test/Food order for the family", -45050),
            (on(18), f"UPI/CR/{ref + 5}/MEENA K/TEST/meena@test/Paym", 150000),
            (on(20), f"IMPS/P2A/{ref + 6}/SURESH TESTER/shared", -200000),
        ]
    first = planned[0][0]
    planned.append((first + timedelta(days=9), "DEMO LOAN DISBURSEMENT 991", 10000000))
    planned.append((first + timedelta(days=40), "ACH RETURN CHARGES 0021", -59000))
    entries, balance = [], 1234567
    for day, text, amount in sorted(planned, key=lambda item: item[0]):
        balance += amount
        entries.append(Entry(day, text, amount, balance))
    return entries


def indian(paise: int) -> str:
    whole, part = divmod(abs(paise), 100)
    text = str(whole)
    head, tail = text[:-3], text[-3:]
    while head:
        tail, head = f"{head[-2:]},{tail}", head[:-2]
    return f"{tail}.{part:02d}"


def _split(amount: int) -> tuple[str, str]:
    return ("", indian(amount)) if amount > 0 else (indian(amount), "")


def _period(entries: list[Entry]) -> tuple[date, date]:
    end = entries[-1].day
    return entries[0].day.replace(day=1), end.replace(day=monthrange(end.year, end.month)[1])


def make_statement(layout: str, entries: list[Entry], account: str = "00000012345678901") -> bytes:
    if layout == "sbi_pictures":
        return _sbi(entries, account, pictures=True)
    maker = {"sbi": _sbi, "hdfc": _hdfc, "icici": _icici, "generic": _generic, "aa": _aa}[layout]
    return maker(entries, account)


def _grid(header: list[str], title: list[str], rows: list[list[str]], widths: list[int]) -> bytes:
    """A table with every cell ruled and long text wrapped inside its cell."""
    small = getSampleStyleSheet()["Normal"].clone("small", fontSize=7, leading=8)
    normal = getSampleStyleSheet()["Normal"]
    cells = [[Paragraph(cell, small) for cell in row] for row in [title, *rows]]
    table = Table(cells, colWidths=widths, repeatRows=1)
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, "black")]))
    buffer = io.BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=25, rightMargin=25)
    document.build([*(Paragraph(line, normal) for line in header), table])
    return buffer.getvalue()


def _sbi(entries: list[Entry], account: str, pictures: bool = False) -> bytes:
    start, end = _period(entries)

    def day(value: date) -> str:
        return f"{value.day} {value:%b %Y}"

    header = [
        "Account Name : Mr. TEST BORROWER ONE",
        "Address : 1 SAMPLE STREET, TEST CITY",
        f"Account Number : {account}",
        "Account Description : REGULAR SAVINGS",
        "IFS Code : SBIN0000000",
        f"Account Statement from {day(start)} to {day(end)}",
    ]
    title = [
        "Txn Date",
        "Value Date",
        "Description",
        "Ref No./Cheque No.",
        "Debit",
        "Credit",
        "Balance",
    ]
    if pictures:  # SBI's newer statements draw every heading but the last as a picture
        title[:-1] = [""] * 6
    rows = [
        [day(e.day), day(e.day), e.text, "TRANSFER", *_split(e.amount), indian(e.balance)]
        for e in entries
    ]
    return _grid(header, title, rows, [42, 42, 180, 80, 62, 62, 72])


def _icici(entries: list[Entry], account: str) -> bytes:
    """Newest transaction first, as some net banking exports are."""
    start, end = _period(entries)
    header = [
        "ICICI Bank - Detailed Statement",
        "Name: TEST BORROWER THREE",
        f"Account Number {account} (INR) - Savings",
        f"Transaction Date from {start:%d/%m/%Y} to {end:%d/%m/%Y}",
    ]
    title = [
        "S No.", "Value Date", "Transaction Date", "Cheque Number", "Transaction Remarks",
        "Withdrawal Amount (INR)", "Deposit Amount (INR)", "Balance (INR)",
    ]  # fmt: skip
    rows = [
        [str(n), f"{e.day:%d/%m/%Y}", f"{e.day:%d/%m/%Y}", "-", e.text]
        + [text or "0.00" for text in _split(e.amount)]
        + [indian(e.balance)]
        for n, e in enumerate(reversed(entries), start=1)
    ]
    return _grid(header, title, rows, [25, 52, 55, 45, 170, 65, 60, 68])


def _hdfc(entries: list[Entry], account: str) -> bytes:
    """Only the columns are ruled; headings are centred and narrations wrap."""
    start, end = _period(entries)
    edges = [25, 65, 265, 345, 385, 450, 515, 575]
    titles = [
        "Date",
        "Narration",
        "Chq./Ref.No.",
        "Value Dt",
        "Withdrawal Amt.",
        "Deposit Amt.",
        "Closing Balance",
    ]
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=A4)
    per_page = 22
    for page, first in enumerate(range(0, len(entries), per_page), start=1):
        canvas.setFont("Helvetica", 8)
        for index, line in enumerate(
            [
                "HDFC BANK LIMITED",
                "MR TEST BORROWER TWO",
                f"Account No : {account}   SAVINGS",
                "RTGS/NEFT IFSC : HDFC0000000",
                f"From : {start:%d/%m/%Y} To : {end:%d/%m/%Y}",
            ]
        ):
            canvas.drawString(30, 810 - index * 11, line)
        canvas.setFont("Helvetica", 7)
        for left, right, text in zip(edges, edges[1:], titles, strict=False):
            canvas.drawCentredString((left + right) / 2, 742, text)
        y = 728.0
        for e in entries[first : first + per_page]:
            debit, credit = _split(e.amount)
            canvas.drawString(27, y, f"{e.day:%d/%m/%y}")
            canvas.drawString(67, y, e.text[:42])
            canvas.drawString(268, y, f"{abs(e.amount):016d}")
            canvas.drawString(348, y, f"{e.day:%d/%m/%y}")
            for right, text in ((448, debit), (513, credit), (573, indian(e.balance))):
                canvas.drawRightString(right, y, text)
            if e.text[42:]:
                y -= 9
                canvas.drawString(67, y, e.text[42:])
            y -= 13
        for x in edges:
            canvas.line(x, 752, x, y)
        canvas.line(25, 752, 575, 752)
        canvas.line(25, 737, 575, 737)
        canvas.line(25, y, 575, y)
        canvas.drawString(30, 40, f"Page No .: {page}  This is a computer generated statement")
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def _generic(entries: list[Entry], account: str) -> bytes:
    """No ruling, one amount column with Dr/Cr, headings on the first page only."""
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=A4)
    canvas.setFont("Helvetica", 8)
    canvas.drawString(30, 800, "SAMPLE COOPERATIVE BANK")
    canvas.drawString(30, 788, "Customer Name : TEST BORROWER FOUR")
    canvas.drawString(30, 776, f"A/C No: {account}   Current Account")
    y = 750.0
    for x, text in (
        (30, "Date"),
        (95, "Particulars"),
        (400, "Amount"),
        (460, "Dr/Cr"),
        (520, "Balance"),
    ):
        canvas.drawString(x, y, text)
    canvas.drawString(95, y - 14, "Opening Balance")
    canvas.drawRightString(550, y - 14, indian(entries[0].balance - entries[0].amount))
    y -= 28
    for e in entries:
        if y < 60:
            canvas.showPage()
            canvas.setFont("Helvetica", 8)
            y = 800
        canvas.drawString(30, y, f"{e.day:%d-%b-%Y}")
        canvas.drawString(95, y, e.text)
        canvas.drawRightString(430, y, indian(e.amount))
        canvas.drawString(464, y, "CR" if e.amount > 0 else "DR")
        canvas.drawRightString(550, y, indian(e.balance))
        y -= 14
    canvas.drawString(95, y - 20, "Closing Balance")
    canvas.save()
    return buffer.getvalue()


def _wrap(text: str, width: float) -> list[str]:
    """Break at spaces, dropping them, and inside a word only if it is wider than a line."""

    def fits(value: str) -> bool:
        return stringWidth(value, "Helvetica", 7) <= width

    lines = [""]
    for word in text.split(" "):
        joined = f"{lines[-1]} {word}" if lines[-1] else word
        if fits(joined):
            lines[-1] = joined
            continue
        if lines[-1]:
            lines.append("")
        for char in word:
            if not fits(lines[-1] + char):
                lines.append("")
            lines[-1] += char
    return lines


def _aa(entries: list[Entry], account: str) -> bytes:
    """Account Aggregator style: details in a table, timestamps, and narrations that are
    cut inside words. The first line of an NEFT narration runs into the next column."""
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=A4)

    def table(top: float, edges: list[int], rows: list[list[list[str]]]) -> float:
        y = top
        for row in rows:
            height = 9 * max(map(len, row)) + 4
            canvas.setFont("Helvetica", 7)
            for left, right, lines in zip(edges, edges[1:], row, strict=False):
                canvas.rect(left, y - height, right - left, height)
                for number, line in enumerate(lines):
                    canvas.drawString(left + 2, y - 9 - number * 9, line)
            y -= height
        return y

    canvas.setFont("Helvetica", 8)
    canvas.drawString(30, 810, f"Canara Bank   Account Number: {account}")
    labels = ["Name", "IFSC", "Account Type", "Account Sub Type", "Facility"]
    values = ["TEST BORROWER FIVE", "CNRB0000000", "REGULAR", "SAVINGS", "NO_FACILITY_ GRANTED"]
    y = table(795, [30, 150, 230, 310, 400, 520], [[[x] for x in labels], [[x] for x in values]])
    edges = [30, 95, 160, 245, 300, 370, 450]
    titles = [
        ["Transaction", "Timestamp"], ["Value Date"], ["Narration"],
        ["Type"], ["Amount"], ["Balance"],
    ]  # fmt: skip
    rows = []
    for e in entries:
        head, dash, rest = e.text.partition("0001-")
        lines = [head + dash, *_wrap(rest, 79)] if dash else _wrap(e.text, 79)
        kind = "CREDIT" if e.amount > 0 else "DEBIT"
        stamp = [f"{e.day:%d-%m-%Y}", "10:15:00"]
        amounts = [[indian(e.amount)], [indian(e.balance)]]
        rows.append([stamp, [f"{e.day:%d-%m-%Y}"], lines, [kind], *amounts])
    for first in range(0, len(rows), 12):
        table(y - 15, edges, [titles, *rows[first : first + 12]])
        canvas.showPage()
        y = 815
    canvas.save()
    return buffer.getvalue()


def main() -> None:
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else "data/samples")
    folder.mkdir(parents=True, exist_ok=True)
    for number, layout in enumerate(LAYOUTS, start=1):
        entries = make_entries(seed=number)
        pdf = make_statement(layout, entries, account=f"9900000{number}1234{number}")
        (folder / f"synthetic_{layout}.pdf").write_bytes(pdf)
    print(f"Wrote {len(LAYOUTS)} synthetic statements to {folder}")


if __name__ == "__main__":
    main()
