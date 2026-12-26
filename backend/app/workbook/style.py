"""The look of Orchestrator's workbook: blue titles, grey headings and an orange total."""

from collections.abc import Iterable
from datetime import date, datetime
from typing import Any

from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

NUMBER, DAY = "#,##0.00", "yyyy-mm-dd"
WIDEST = 50
_line = Side(style="thin")
_box = Border(left=_line, right=_line, top=_line, bottom=_line)
_blue, _grey, _orange = (PatternFill("solid", fgColor=c) for c in ("002060", "D9D9D9", "FC7303"))


class Sheet:
    def __init__(self, sheet: Worksheet) -> None:
        self.sheet = sheet

    def put(self, row: int, column: int, value: Any) -> None:
        """A plain cell; numbers and dates get CRIF's formats."""
        if value is None:
            return
        if isinstance(value, date) and not isinstance(value, datetime):
            value = datetime(value.year, value.month, value.day)
        cell = self.sheet.cell(row, column, value)
        if isinstance(value, str) and value.startswith("="):  # a narration is never a formula
            cell.data_type = "s"
        if isinstance(value, datetime):
            cell.number_format = DAY
        elif isinstance(value, int | float):
            cell.number_format = NUMBER

    def formula(self, row: int, column: int, formula: str) -> None:
        self.sheet.cell(row, column, formula).number_format = NUMBER

    def title(self, row: int, text: str, last: int, first: int = 1) -> None:
        for column in range(first, last + 1):
            self.sheet.cell(row, column).border = _box
        cell = self.sheet.cell(row, first, text)
        cell.data_type = "s"  # a file name is never a formula
        cell.font, cell.fill = Font(name="Calibri", size=11, bold=True, color="FFFFFF"), _blue
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.number_format = NUMBER
        if last > first:
            self.sheet.merge_cells(start_row=row, end_row=row, start_column=first, end_column=last)

    def heading(self, row: int, column: int, text: Any, align: str = "left") -> None:
        cell = self.sheet.cell(row, column, text)
        cell.font, cell.fill = Font(name="Calibri", size=11, bold=True), _grey
        cell.alignment = Alignment(horizontal=align, vertical="center")
        if isinstance(text, int | float):
            cell.number_format = NUMBER

    def headings(self, row: int, texts: Iterable[Any], align: str = "left", first: int = 1) -> None:
        for column, text in enumerate(texts, first):
            if text is not None:
                self.heading(row, column, text, align)

    def total(self, row: int, column: int, value: Any, align: str = "right") -> None:
        cell = self.sheet.cell(row, column, value)
        cell.font, cell.fill, cell.border = Font(name="Calibri", size=11, bold=True), _orange, _box
        cell.alignment = Alignment(horizontal=align, vertical="center")
        cell.number_format = NUMBER

    def wrap(self, row: int, column: int, align: str = "left") -> None:
        self.sheet.cell(row, column).alignment = Alignment(
            horizontal=align, vertical="center", wrap_text=True
        )

    def number_with_line(self, row: int, column: int, number: int) -> None:
        cell = self.sheet.cell(row, column, number)
        cell.alignment = Alignment(horizontal="center")
        cell.border = Border(left=Side(style="thick"))

    def center(self, row: int, column: int) -> None:
        self.sheet.cell(row, column).alignment = Alignment(horizontal="center", vertical="center")

    def right(self, row: int, column: int) -> None:
        self.sheet.cell(row, column).alignment = Alignment(horizontal="right", vertical="center")

    def fit(self, widths: dict[int, float] | None = None, widest: float = WIDEST) -> None:
        """Columns as wide as their longest text, up to a limit; titles do not count."""
        merged = {(r.min_row, r.min_col) for r in self.sheet.merged_cells.ranges}
        longest: dict[int, int] = {}
        for cells in self.sheet.iter_rows():
            for cell in cells:
                if cell.value is None or (cell.row, cell.column) in merged:
                    continue
                shown = 15 if cell.number_format == NUMBER else len(str(cell.value))
                shown = 10 if cell.number_format == DAY else shown
                longest[cell.column] = max(longest.get(cell.column, 0), shown)
        for column, length in longest.items():
            width = (widths or {}).get(column, min(length, widest) + 0.7)
            self.sheet.column_dimensions[get_column_letter(column)].width = width
