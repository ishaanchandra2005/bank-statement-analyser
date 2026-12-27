"""Find the transaction table on each page and return its rows as text per column.

Two readers cover the common layouts: tables with a drawn grid are read cell by
cell; everything else is read by the position of each word under the headings.
"""

import re
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field, replace
from itertools import pairwise
from typing import Any

from app.pipeline.parsers.holder import find_details
from app.pipeline.parsers.summary import is_summary_line
from app.pipeline.parsers.values import (
    DATE_PATTERN,
    MONEY_WORD,
    heading_field,
    is_table_heading,
    parse_date,
    parse_money,
    signed_money,
)

Row = dict[str, str]
MONEY_FIELDS = ("debit", "credit", "amount", "balance")
FOOTER = re.compile(
    r"^\W*(page\b|statement summary|opening balance|closing balance|(grand |sub ?)?total\b"
    r"|this is a|computer generated|generated (on|by)|registered office|legends?\b"
    r"|end of statement|brought forward|carried forward|disclaimer|\*{2,}|-{5,})",
    re.IGNORECASE,
)


CELL_MARGIN = 2.0  # Account Aggregator statements start each value this far into its cell


CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
TIME = re.compile(r"\d{1,2}:\d{2}(:\d{2})?")
CARRIED = re.compile(r"\b(brought|carried) forward\b|\b([bc])/f\b", re.IGNORECASE)
FRONT_LINES = 120  # how much of the pages before the first table is kept
NO_HEADING = ["Date", "Description", "Amount", "Balance"]  # of a table printed without one
CURRENCY = re.compile(r"^([-+]|inr|rs\.?|₹)$", re.IGNORECASE)


@dataclass
class Column:
    field: str | None
    x0: float
    x1: float
    label: str = ""


@dataclass
class PageRows:
    preamble: str | None  # text above the table, or None if the page has no heading row
    rows: list[Row] = field(default_factory=list)
    carried: str = ""  # the end of the last narration on the page before
    before: list[Row] = field(default_factory=list)  # rows above the heading: the table before
    brought: str = ""  # the balance printed as brought forward at the top of the page
    forward: str = ""  # the balance printed as carried forward at its foot
    reader: str = "none"  # which reader found the rows


@dataclass
class Memory:
    """The last heading seen, for pages that continue a table without repeating it."""

    grid: list[str | None] | None = None
    columns: list[Column] | None = None
    centred: bool | None = None  # narrations are centred on their date, not below it
    text_x0: float | None = None  # left edge of the last narration
    grid_columns: list[Column] | None = None  # where the columns of the last grid are
    heading_columns: list[Column] | None = None  # where the cells of its heading are
    boxed_span: tuple[int, int] | None = None  # left and right of rows without column lines
    # where the amounts of each column stand, by the heading they were found under
    amount_places: dict[tuple[tuple[str | None, int], ...], list[tuple[float, float]]] = field(
        default_factory=dict
    )
    cut_date: str = ""  # the date of a row whose other half is on the next page
    front: list[str] = field(default_factory=list)  # lines of the pages before the first table
    page_gaps: int = 0  # pages whose balance brought forward is not the one carried forward
    heading: list[str] = field(default_factory=list)  # the first heading, as printed
    summary: list[str] = field(default_factory=list)  # lines with a printed balance or total
    characters: int = 0
    text_pages: int = 0
    image_pages: int = 0


def read_page(page: Any, memory: Memory) -> PageRows:
    lines = _lines(page)
    texts = [_text(line) for line in lines]
    memory.characters += sum(map(len, texts))
    memory.summary += [text for text in texts if is_summary_line(text)]
    result = _read_grid(page, lines, memory)
    if result is None:
        # A grid that misses rows of the page: read the page by the places of its columns.
        memory.columns = memory.columns or memory.grid_columns
        result = _read_words(lines, memory)
    if result.preamble is not None:
        printed_above = set(result.preamble.split("\n"))
        above = [line for line in lines if _text(line) in printed_above]
        for label, value in find_details(above).items():
            result.preamble += f"\n@{label}: {value}"
        # What the pages before the first table say, such as the bank's name on a cover
        # page, comes after the text above the table itself, which goes first.
        result.preamble += "".join(f"\n{text}" for text in memory.front)
        memory.front = []
    elif not result.rows and not memory.heading and len(memory.front) < FRONT_LINES:
        memory.front += texts[: FRONT_LINES - len(memory.front)]
    return result


def _lines(page: Any) -> list[list[dict[str, Any]]]:
    words = page.extract_words(x_tolerance=1.5, y_tolerance=2)
    for word in words:  # control characters are not text, and a spreadsheet refuses them
        word["text"] = CONTROL.sub("", word["text"])
    words = [word for word in words if word["text"]]
    lines: list[list[dict[str, Any]]] = []
    for word in sorted(words, key=lambda word: (word["top"], word["x0"])):
        if lines and abs(word["top"] - lines[-1][0]["top"]) <= 3:
            lines[-1].append(word)
        else:
            lines.append([word])
    return [sorted(line, key=lambda word: word["x0"]) for line in lines]


def _text(line: list[dict[str, Any]]) -> str:
    return " ".join(word["text"] for word in line)


# --- tables with a drawn grid ---


def _read_grid(page: Any, lines: list[list[dict[str, Any]]], memory: Memory) -> PageRows | None:
    result = PageRows(preamble=None, reader="grid")
    details: list[str] = []
    runs = _text_runs(page)
    used: dict[int, Any] = {}  # the tables that hold transactions, not a frame around the page
    merged = 0
    heading_table = 0  # the table that has the heading, on this page
    for table in page.find_tables():
        cells = [[CONTROL.sub("", cell or "") for cell in row] for row in table.extract()]
        boxes = [row.cells for row in table.rows]
        details.extend(_label_lines(_cells_from_page(cells, boxes, page)))
        for row, row_boxes in zip(cells, boxes, strict=True):
            fields = _name_columns(row)
            if _only_balance_is_text(row):
                fields = _infer_fields(cells) or list(memory.grid or fields)
            if is_table_heading({name for name in fields if name}):
                memory.grid = _first_of_each(fields)
                heading_table = id(table)
                memory.heading_columns = [
                    Column(name, box[0], box[2])
                    for name, box in zip(memory.grid, row_boxes, strict=False)
                    if box is not None and len(memory.grid) == len(row_boxes)
                ]
                memory.heading = memory.heading or [_squash(text) for text in row]
                if result.preamble is None:
                    above = [line for line in lines if line[0]["top"] < table.bbox[1]]
                    result.preamble = "\n".join([*map(_text, above), *details])
            elif sum(box is not None for box in row_boxes) == 1 and len(row) > 2:
                # One cell across the table: only the heading has column lines. The row is
                # still boxed, so its words are sorted by the columns of the heading.
                box = next(box for box in row_boxes if box is not None)
                span = (round(box[0]), round(box[2]))
                known = id(table) == heading_table or span == memory.boxed_span
                if known and memory.heading_columns and any(cell.strip() for cell in row):
                    used[id(table)] = table
                    memory.boxed_span = span
                    result.rows.append(_row_in(lines, [box], memory.heading_columns))
                else:
                    merged += 1
            elif memory.grid and len(row) == len(memory.grid):
                used[id(table)] = table
                memory.grid_columns = memory.grid_columns or _columns_of(memory.grid, row_boxes)
                result.rows.append(
                    _grid_row(memory.grid, _repair(row, row_boxes, memory.grid, runs))
                )
            elif memory.grid_columns and _same_grid(row_boxes, memory.grid_columns):
                # a column that is empty on this page has no lines of its own here
                used[id(table)] = table
                result.rows.append(_row_in(lines, row_boxes, memory.grid_columns))
    # Several dates in one cell: only the columns are ruled, so rows cannot be told apart.
    if not result.rows or any(_date_count(row.get("date", "")) > 1 for row in result.rows):
        return None
    # Only the heading has column lines: the rows below it are to be read by word position.
    dated = any(row.get("date") or row.get("value_date") for row in result.rows)
    if merged and not dated:
        return None
    tables = list(used.values())
    outside = _dated_lines_outside(lines, tables)
    top, bottom = _extent(tables)
    # Boxes drawn around each text, of different heights, do not make rows: the grid then
    # gives a date and an amount to far fewer rows than the page has lines with both.
    printed = sum(top - 2 <= line[0]["top"] <= bottom + 2 for line in _dated_lines(lines))
    read = sum(
        bool(parse_date(row.get("date", "")) or parse_date(row.get("value_date", "")))
        and any(row.get(name, "").strip() for name in MONEY_FIELDS)
        for row in result.rows
    )
    if printed - read >= 2 and read < 0.8 * printed:
        return None
    at_an_edge = all(not top <= line[0]["top"] <= bottom for line in outside)
    if outside and (len(outside) > 2 or not at_an_edge or not memory.grid_columns):
        return None  # the boxes shade some of the rows; they are not a grid
    columns = memory.grid_columns or []
    first = [_row_at(line, columns) for line in outside if line[0]["top"] < top]
    last = [_row_at(line, columns) for line in outside if line[0]["top"] > bottom]
    if result.preamble is None and not first and columns:
        first = _second_half(lines, top, columns, memory)
    result.rows = [*first, *result.rows, *last]
    memory.cut_date = _lone_date(lines, bottom) if columns else ""
    return result


def _extent(tables: list[Any]) -> tuple[float, float]:
    return min(table.bbox[1] for table in tables), max(table.bbox[3] for table in tables)


def _dated_lines(lines: list[list[dict[str, Any]]]) -> list[list[dict[str, Any]]]:
    """The lines that start with a date and hold an amount: each is a transaction."""
    return [
        line
        for line in lines
        if parse_date(_text(line)) and any(MONEY_WORD.match(word["text"]) for word in line[1:])
    ]


def _columns_of(fields: list[str | None], boxes: list[Any]) -> list[Column] | None:
    """The columns of a grid row, for reading by word position where the grid ends."""
    if any(box is None for box in boxes):
        return None
    return [Column(name, box[0], box[2]) for name, box in zip(fields, boxes, strict=True)]


def _same_grid(boxes: list[Any], columns: list[Column]) -> bool:
    """Whether a row with fewer cells is a row of the same grid: it ends where the grid ends,
    and each of its cells starts where a column starts. The lines of a column that is empty
    on a page, or of the first column, may not be drawn there."""
    if not 2 < len(boxes) < len(columns) or any(box is None for box in boxes):
        return False
    starts = [column.x0 for column in columns]
    near = max(2.0, 0.01 * (columns[-1].x1 - starts[0]))  # the lines shift a little by page
    return abs(boxes[-1][2] - columns[-1].x1) <= near and all(
        any(abs(box[0] - start) <= near for start in starts) for box in boxes
    )


def _row_in(lines: list[list[dict[str, Any]]], boxes: list[Any], columns: list[Column]) -> Row:
    top, bottom = min(box[1] for box in boxes), max(box[3] for box in boxes)
    words = [
        word
        for line in lines
        for word in line
        if top <= (word["top"] + word["bottom"]) / 2 < bottom
    ]
    return _row_at(words, columns)


def _row_at(line: list[dict[str, Any]], columns: list[Column]) -> Row:
    """A row printed just outside the drawn grid, or in a box without column lines, from the
    places of its words. Words on a lower line of the same cell start a new line."""
    row: Row = {}
    tops: dict[str, float] = {}
    for word in line:
        middle = (word["x0"] + word["x1"]) / 2
        name = next((c.field for c in columns if c.field and c.x0 <= middle < c.x1), None)
        if name:
            gap = "\n" if word["top"] - tops.get(name, word["top"]) > 3 else " "
            row[name] = f"{row[name]}{gap}{word['text']}" if name in row else word["text"]
            tops[name] = word["top"]
    return row


def _second_half(
    lines: list[list[dict[str, Any]]], top: float, columns: list[Column], memory: Memory
) -> list[Row]:
    """A row cut in two by the end of a page: its date was the last line of the page before,
    and the rest is the line above this page's grid."""
    before = [line for line in lines if line[0]["top"] < top - 2]
    if not before:
        return []
    row = _row_at(before[-1], columns)
    amounts = [row.get(name, "") for name in ("debit", "credit", "amount")]
    whole = MONEY_WORD.match(row.get("balance", "").replace(" ", "")) and any(
        MONEY_WORD.match(text.replace(" ", "")) for text in amounts
    )
    if not whole or parse_date(row.get("date", "")):
        return []
    return [row | {"date": memory.cut_date}] if memory.cut_date else [row]


def _lone_date(lines: list[list[dict[str, Any]]], bottom: float) -> str:
    """The date of a row that continues on the next page, if the line below the grid is one."""
    after = [line for line in lines if line[0]["top"] > bottom - 2]
    match = after and re.fullmatch(
        r"(\d{1,2})\W{0,3}(\d{1,2})\W{0,3}(\d{4})( \d{1,2}:\d{2}(:\d{2})?)?", _text(after[0])
    )
    return "{}-{}-{}".format(*match.groups()[:3]) if match else ""


def _dated_lines_outside(
    lines: list[list[dict[str, Any]]], tables: list[Any]
) -> list[list[dict[str, Any]]]:
    """The transaction lines outside every drawn box that start where the dates inside the
    boxes start."""

    def inside(line: list[dict[str, Any]]) -> bool:
        top = line[0]["top"]
        return any(table.bbox[1] - 2 <= top <= table.bbox[3] + 2 for table in tables)

    dated = _dated_lines(lines)
    starts = [line[0]["x0"] for line in dated if inside(line)]
    return [
        line
        for line in dated
        if not inside(line) and any(abs(line[0]["x0"] - start) <= 3 for start in starts)
    ]


def _name_columns(headings: list[str]) -> list[str | None]:
    """ "Debit/Credit" holds amounts, unless there is an amount column too. Then it is the type."""
    fields = [heading_field(text) for text in headings]
    if fields.count("amount") > 1:
        for index, text in enumerate(headings):
            if fields[index] == "amount" and re.fullmatch(
                r"(debit|dr) ?/ ?(credit|cr)|(credit|cr) ?/ ?(debit|dr)", _squash(text), re.I
            ):
                fields[index] = "type"
    return fields


def _squash(text: str) -> str:
    return " ".join(text.split())


def _only_balance_is_text(row: list[str]) -> bool:
    """SBI draws its headings as pictures, apart from the last one."""
    return len(row) >= 5 and not any(row[:-1]) and heading_field(row[-1]) == "balance"


def _infer_fields(cells: list[list[str]]) -> list[str | None] | None:
    """Work out the columns from their contents: dates first, the longest text is the
    narration, and the two columns before the balance hold the money."""
    rows = [row for row in cells if parse_date(row[0]) and parse_money(row[-1])]
    if not rows:
        return None
    last = len(rows[0]) - 1
    money = [last - 2, last - 1]
    if not all(_is_amount_or_blank(row[index]) for row in rows for index in money):
        return None
    fields: list[str | None] = [None] * (last + 1)
    fields[0], fields[last] = "date", "balance"
    others = list(range(1, last - 2))
    if others and all(parse_date(row[others[0]]) for row in rows):
        fields[others.pop(0)] = "value_date"
    if not others:
        return None
    text = max(others, key=lambda index: sum(len(row[index]) for row in rows))
    fields[text] = "description"
    for index in others:
        if index != text:
            fields[index] = "ref"
            break
    names = ("credit", "debit") if _credit_comes_first(rows) else ("debit", "credit")
    fields[money[0]], fields[money[1]] = names
    return fields


def _is_amount_or_blank(cell: str) -> bool:
    text = "".join(cell.split())
    return text in ("", "-") or bool(MONEY_WORD.match(text))


def _credit_comes_first(rows: list[list[str]]) -> bool:
    """Let the running balance decide which money column adds to it."""
    changes = []
    for row in rows:
        first, second = parse_money(row[-3]), parse_money(row[-2])
        changes.append((second[0] if second else 0) - (first[0] if first else 0))
    balances = [signed_money(row[-1]) or 0 for row in rows]
    normal = swapped = 0
    for index in range(1, len(rows)):
        step = balances[index] - balances[index - 1]
        # Oldest first, the step is this row's amount; newest first, the row above's, negated.
        normal += step in (changes[index], -changes[index - 1])
        swapped += step in (-changes[index], changes[index - 1])
    return swapped > normal


@dataclass
class Run:
    """Characters written one after another on one line, as the PDF stores them."""

    text: str
    x0: float
    x1: float
    middle: float
    first: float  # width of the first character


def _text_runs(page: Any, starts: Collection[float] = ()) -> list[Run]:
    """A run also ends where the text of another cell starts, if those places are given.
    Empty when the PDF does not store spaces, as runs then say nothing about words."""
    runs: list[Run] = []
    if not any(char["text"] == " " for char in page.chars):
        return runs
    for char in page.chars:
        middle = (char["top"] + char["bottom"]) / 2
        last = runs[-1] if runs else None
        new_cell = any(abs(char["x0"] - start) < 0.05 for start in starts)
        if (
            last
            and not new_cell
            and abs(last.middle - middle) < 1
            and abs(char["x0"] - last.x1) < 1
        ):
            last.text += char["text"]
            last.x1 = char["x1"]
        else:
            width = char["x1"] - char["x0"]
            runs.append(Run(char["text"], char["x0"], char["x1"], middle, width))
    return runs


def _repair(row: list[str], boxes: Any, fields: list[str | None], runs: list[Run]) -> list[str]:
    """Re-read narrations from the runs that start in their cell.

    Long narrations can be printed past the edge of their cell. Reading by position
    would cut them off and add the rest to the next column.
    """
    if "description" not in fields:
        return row
    index = fields.index("description")
    box = boxes[index]
    if not box:
        return row
    x0, top, x1, bottom = box
    lines = _cell_lines([run for run in runs if x0 - 1 <= run.x0 < x1], top, bottom)
    printed = "".join("".join(run.text for run in lines).split())
    if not printed or printed[:8] not in "".join(row[index].split())[:10]:
        return row
    # A line that reaches the next column is stored joined to the type printed there.
    lines = [
        replace(run, text=re.sub(r"(DEBIT|CREDIT)$", "", run.text)) if run.x1 > x1 + 8 else run
        for run in lines
    ]
    # Text is wrapped a little inside the cell: leave three left margins.
    text = _unwrap(lines, right_edge=x1 - 3 * max(lines[0].x0 - x0, 1))
    return [*row[:index], text, *row[index + 1 :]]


def _cell_lines(column: list[Run], top: float, bottom: float) -> list[Run]:
    """The runs of one cell. The last line of a full cell can be printed just below its
    border. It is then much closer to the next cell's first line than lines ever are."""
    column = sorted(column, key=lambda run: run.middle)
    lines: list[Run] = []
    if not column:
        return lines
    for run, after in zip(column, [*column[1:], None], strict=True):
        overflow = (
            after is not None
            and 1 < after.middle - run.middle < 5
            and abs(after.x0 - run.x0) < 1
            and len(run.text) < 25
        )
        middle = run.middle - 8 if overflow else run.middle
        if top <= middle <= bottom:
            lines.append(run)
    return lines


SPLIT_WORD = "\u2060"  # an invisible character where a line break fell inside a word


def _unwrap(lines: list[Run], right_edge: float) -> str:
    """Join wrapped lines. A line that stopped while the next character still fitted was
    broken at a space, which the PDF leaves out, or after a hyphen. Any other line was
    full, so the break fell inside a word, which is marked."""
    text = lines[0].text
    for before, after in zip(lines, lines[1:], strict=False):
        had_room = before.x1 + after.first <= right_edge
        text += f" {after.text}" if had_room and not text.endswith("-") else SPLIT_WORD + after.text
    return text


def _cells_from_page(cells: list[list[str]], boxes: list[Any], page: Any) -> list[list[str]]:
    """Account details, read like narrations: a value too wide for its cell stays whole
    instead of losing its last letters to the next cell."""
    if not any("Name" in row or "IFSC" in row for row in cells):
        return cells
    edges = {box[0] for row in boxes for box in row if box}
    runs = _text_runs(page, {edge + CELL_MARGIN for edge in edges})
    if not runs:
        return cells
    result = []
    for number, (row, row_boxes) in enumerate(zip(cells, boxes, strict=True), start=1):
        # The last line of an address can be under the border, in the gap before the next table.
        next_box = (
            next((box for box in boxes[number] if box), None) if number < len(boxes) else None
        )
        below = 8 if next_box is None or next_box[3] - next_box[1] < 12 else 0
        texts = []
        for cell, box in zip(row, row_boxes, strict=True):
            if not box:
                texts.append(cell)
                continue
            x0, top, x1, bottom = box
            inside = [
                run
                for run in runs
                if x0 - 1.5 <= run.x0 < x1 - 1.5 and top <= run.middle <= bottom + below
            ]
            inside.sort(key=lambda run: (round(run.middle), run.x0))
            text = ""
            for before, run in zip([None, *inside], inside, strict=False):
                same_line = before and before.middle == run.middle and run.x0 - before.x1 < 1
                text += run.text if same_line or not before else f"\n{run.text}"
            texts.append(text)
        result.append(texts)
    return result


def _label_lines(cells: list[list[str]]) -> list[str]:
    """Account details laid out as a row of labels above a row of values."""
    lines = []
    for labels, values in zip(cells, cells[1:], strict=False):
        if len(labels) == len(values) and "ifsc" in " ".join(labels).lower() or "Name" in labels:
            for label, value in zip(labels, values, strict=False):
                if label.strip():  # a blank value is kept: it says there is nothing to find
                    lines.append(f"@{' '.join(label.split())}: {' '.join(value.split())}")
    return lines


def _first_of_each(fields: list[str | None]) -> list[str | None]:
    return [name if name not in fields[:index] else None for index, name in enumerate(fields)]


def _grid_row(fields: list[str | None], cells: list[str]) -> Row:
    # Line breaks are kept in descriptions: a word may have been split at one.
    row = {
        name: "\n".join(cell.splitlines()) if name == "description" else " ".join(cell.split())
        for name, cell in zip(fields, cells, strict=True)
        if name
    }
    # "12-Mar-26 (13-Mar-26)" under "Date (Value Date)": the day it was entered, and in
    # brackets the day it counts from.
    both = BRACKETED_DATE.fullmatch(row.get("date", ""))
    if both and "value_date" not in row:
        row["date"], row["value_date"] = both.group(1).strip(), both.group(2).strip()
    return row


BRACKETED_DATE = re.compile(r"([^()]*\d[^()]*)\(([^()]*\d[^()]*)\)")


def _date_count(text: str) -> int:
    """How many rows' dates a cell holds. A date in brackets is the same row's value date."""
    text = re.sub(r"\([^()]*\)", "", text)
    return len(
        re.findall(r"\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{1,2}[- ][A-Za-z]{3}[- ]\d{2}", text)
    )


# --- everything else ---


def _read_words(lines: list[list[dict[str, Any]]], memory: Memory) -> PageRows:
    heading = _find_heading(lines)
    result = PageRows(preamble=None)
    result.brought, result.forward = _forwarded(lines, "brought"), _forwarded(lines, "carried")
    if not heading and not memory.columns and (found := _columns_without_heading(lines)):
        start, memory.columns = found
        memory.heading = memory.heading or NO_HEADING
        result.preamble = "\n".join(map(_text, lines[:start]))
    if heading:
        start, end, columns = heading
        if memory.columns:  # rows of the table before, which goes on above this heading
            rows = _word_rows(lines[:start], memory.columns)
            result.before = [row for row in rows if any(row.get(name) for name in MONEY_FIELDS)]
        result.preamble = "\n".join(map(_text, lines[:start]))
        lines = _with_wrapped_balances(lines[end:], columns)
        memory.columns = _under_the_amounts(lines, columns, memory)
        memory.heading = memory.heading or [column.label for column in memory.columns]
    if memory.columns:
        lines = _with_wrapped_balances(lines, memory.columns)
        centred = _centred_rows(lines, memory)
        if centred is not None:
            result.rows, result.reader = centred, "centred"
            return result
        result.carried = _carried_text(lines, memory)
        result.rows = list(_word_rows(lines, memory.columns))
        result.reader = "words"
        _remember_text_edge(lines, memory)
    return result


def _with_wrapped_balances(
    lines: list[list[dict[str, Any]]], columns: list[Column]
) -> list[list[dict[str, Any]]]:
    """A balance too long for its line is printed alone at the start of the next line. Put it
    back at the end of its row, which has one amount and so no balance."""
    balance = next((column for column in columns if column.field == "balance"), None)
    if balance is None:
        return lines
    result: list[list[dict[str, Any]]] = []
    for line in lines:
        alone = len(line) == 1 and MONEY_WORD.match(line[0]["text"]) and result
        above = result[-1][1:] if alone and _dated_lines(result[-1:]) else []
        if sum(1 for word in above if MONEY_WORD.match(word["text"])) == 1:
            width = line[0]["x1"] - line[0]["x0"]
            moved = line[0] | {"x0": balance.x1 - width, "x1": balance.x1}
            result[-1] = [*result[-1], moved | {"top": result[-1][0]["top"]}]
        else:
            result.append(line)
    return result


def _columns_without_heading(
    lines: list[list[dict[str, Any]]],
) -> tuple[int, list[Column]] | None:
    """The columns of a table that is printed without a heading, and the line it starts at:
    every row starts with a date and ends with an amount and then the balance, and the
    balances end below one another. Which way an amount went, the balances show."""
    rows = [
        (line, [word for word in line[1:] if MONEY_WORD.match(word["text"])])
        for line in lines
        if parse_date(_text(line))
    ]
    full = [(line, money) for line, money in rows if len(money) >= 2]
    if len(full) < 5 or len(full) < 0.8 * len(rows):
        return None
    balances = [money[-1] for _line, money in full]
    amounts = [word for _line, money in full for word in money[:-1]]
    # In large print the right edges of the balances waver by a part of a letter.
    middle = sorted(word["x1"] for word in balances)[len(balances) // 2]
    slack = max(3.0, 0.5 * max(word["bottom"] - word["top"] for word in balances))
    in_line = [word for word in balances if abs(word["x1"] - middle) <= slack]
    edge = max(word["x1"] for word in balances)
    left = min(word["x0"] for word in balances)
    if len(in_line) < 0.9 * len(balances) or any(a["x1"] >= left for a in amounts):
        return None
    dates = [line[0] for line, _money in full]
    first = min(word["x0"] for word in amounts)
    last = max(word["x1"] for word in amounts)
    split = _two_sides([money for _line, money in full], slack)
    money_columns = [Column("amount", first, last, "Amount")]
    if split:
        names = ("debit", "credit") if split[1] else ("credit", "debit")
        money_columns = [
            Column(names[0], first, split[0], names[0].title()),
            Column(names[1], split[0], last, names[1].title()),
        ]
    columns = [
        Column("date", min(w["x0"] for w in dates), max(w["x1"] for w in dates), "Date"),
        Column("description", max(w["x1"] for w in dates) + 5, first - 5, "Description"),
        *money_columns,
        Column("balance", left, edge, "Balance"),
    ]
    start = next(index for index, line in enumerate(lines) if line is rows[0][0])
    return max(0, start - 1), columns


def _two_sides(rows: list[list[dict[str, Any]]], slack: float) -> tuple[float, bool] | None:
    """Where the amounts of a table without a heading end at two places, one for money out
    and one for money in: the place between the two, and whether money out is on the left.
    The balances must say so for every row that they can be asked about, at least four rows
    and both sides among them; otherwise there is one amount column and None is returned."""
    edges = sorted(row[-2]["x1"] for row in rows)
    gap, split = max((right - left, (left + right) / 2) for left, right in pairwise(edges))
    if gap <= 4 * slack:
        return None
    seen = {(left, way): 0 for left in (True, False) for way in (1, -1)}
    for above, row in pairwise(rows):
        before, after = signed_money(above[-1]["text"]), signed_money(row[-1]["text"])
        amount = parse_money(row[-2]["text"])
        if None in (before, after) or not amount or len(row) != 2:
            continue
        change = (after or 0) - (before or 0)
        if abs(change) == amount[0]:
            seen[(row[-2]["x1"] < split, 1 if change > 0 else -1)] += 1
    out_left = seen[(True, -1)] and seen[(False, 1)] and sum(seen.values()) >= 4
    out_right = seen[(True, 1)] and seen[(False, -1)] and sum(seen.values()) >= 4
    if out_left and not seen[(True, 1)] and not seen[(False, -1)]:
        return split, True
    if out_right and not seen[(True, -1)] and not seen[(False, 1)]:
        return split, False
    return None


def _forwarded(lines: list[list[dict[str, Any]]], which: str) -> str:
    """The balance on the page's "brought forward" or "carried forward" line, if it has one."""
    for line in lines:
        found = CARRIED.search(_text(line))
        if found and (found.group(1) or found.group(2)).lower()[0] == which[0]:
            return next((w["text"] for w in reversed(line) if MONEY_WORD.match(w["text"])), "")
    return ""


def _under_the_amounts(
    lines: list[list[dict[str, Any]]], columns: list[Column], memory: Memory
) -> list[Column]:
    """The amount columns, moved to where the amounts are. Amounts are mostly printed with
    their right edges in line, and the heading may stand anywhere above them. If the amounts
    on the page end at as many places as the heading has amount columns, those are the
    columns; a page that leaves a column empty takes them from an earlier page."""
    money = sorted((c for c in columns if c.field in MONEY_FIELDS), key=lambda c: c.x0)
    key = tuple((column.field, round(column.x0)) for column in columns)
    if len(money) < 2:
        return columns
    first = min(column.x0 for column in money) - 45
    rows = [
        [word for word in line[1:] if MONEY_WORD.match(word["text"]) and word["x1"] > first]
        for line in _dated_lines(lines)
    ]
    groups: list[list[dict[str, Any]]] = []
    for word in sorted((word for row in rows for word in row), key=lambda word: word["x1"]):
        if groups and word["x1"] - groups[-1][-1]["x1"] <= 1.5:
            groups[-1].append(word)
        else:
            groups.append([word])
    # Each row has one amount under each heading at most, and its balance is its last amount.
    group_of = {id(word): number for number, group in enumerate(groups) for word in group}
    last = len(groups) - 1 if money[-1].field == "balance" else None
    sound = all(
        len({group_of[id(word)] for word in row}) == len(row)
        and (last is None or len(row) < 2 or group_of[id(row[-1])] == last)
        for row in rows
    )
    # Amounts printed centred end a little apart when their lengths differ: those are one
    # column, not two.
    apart = all(
        right[0]["x1"] - left[-1]["x1"] >= 20
        for left, right in zip(groups, groups[1:], strict=False)
    )
    if sound and apart and len(groups) == len(money) and all(len(g) > 1 for g in groups):
        memory.amount_places[key] = [
            (min(word["x0"] for word in group), max(word["x1"] for word in group))
            for group in groups
        ]
    places = memory.amount_places.get(key)
    if not places:
        return columns
    moved = {id(column): place for column, place in zip(money, places, strict=True)}
    return [Column(c.field, *moved[id(c)], c.label) if id(c) in moved else c for c in columns]


def _find_heading(lines: list[list[dict[str, Any]]]) -> tuple[int, int, list[Column]] | None:
    """A heading may wrap, so try one, two and three lines together."""
    for start in range(len(lines)):
        if not any(heading_field(word["text"]) for word in lines[start]):
            continue
        for size in (1, 2, 3):
            together = lines[start : start + size]
            if any(_holds_values(line) for line in together):
                break  # "Date : 01/01/2026   Balance : 500.00" is about the account
            columns = _heading_columns(together)
            if is_table_heading({column.field for column in columns if column.field}):
                return start, start + size, columns
    return None


def _holds_values(line: list[dict[str, Any]]) -> bool:
    """Whether a line holds a date or an amount: a heading names columns and holds neither."""
    return any(
        MONEY_WORD.match(word["text"]) or re.fullmatch(DATE_PATTERN, word["text"]) for word in line
    )


def _heading_columns(lines: list[list[dict[str, Any]]]) -> list[Column]:
    phrases: list[tuple[float, float, str]] = []
    for line in lines:
        phrases.extend(_phrases(line))
    merged: list[list[Any]] = []
    for x0, x1, text in phrases:  # join the wrapped parts of one heading
        above = next((item for item in merged if x0 < item[1] and x1 > item[0]), None)
        if above:
            above[:] = [min(x0, above[0]), max(x1, above[1]), f"{above[2]} {text}"]
        else:
            merged.append([x0, x1, text])
    merged.sort()
    merged = _with_no_joined(merged)
    fields = _first_of_each(_name_columns([item[2] for item in merged]))
    return [
        Column(name, item[0], item[1], item[2]) for name, item in zip(fields, merged, strict=True)
    ]


def _with_no_joined(headings: list[list[Any]]) -> list[list[Any]]:
    """ "Instr   No" printed wide apart is one heading, not a column "Instr" and a column "No"."""
    joined: list[list[Any]] = []
    for x0, x1, text in headings:
        alone = text.lower().strip(". ") in ("no", "number")
        if alone and joined and x0 - joined[-1][1] < 15 and " " not in joined[-1][2]:
            joined[-1] = [joined[-1][0], x1, f"{joined[-1][2]} {text}"]
        else:
            joined.append([x0, x1, text])
    return joined


def _phrases(line: list[dict[str, Any]]) -> Iterator[tuple[float, float, str]]:
    group = [line[0]]
    for word in line[1:]:
        if word["x0"] - group[-1]["x1"] < 0.45 * (word["bottom"] - word["top"]):
            group.append(word)
            continue
        yield group[0]["x0"], group[-1]["x1"], _text(group)
        group = [word]
    yield group[0]["x0"], group[-1]["x1"], _text(group)


def _is_narration(line: list[dict[str, Any]], columns: list[Column]) -> bool:
    """Only text, left of the money columns: not a footer, nor a balance brought forward."""
    money = min(column.x0 for column in columns if column.field in MONEY_FIELDS)
    text = _text(line)
    return (
        line[0]["x0"] < money
        and not FOOTER.match(text)
        and not CARRIED.search(text)
        and not re.fullmatch(r"((value|post|txn|tran) )?date( date)*", text, re.I)  # of the heading
        and re.search(r"[^\W_]", text) is not None  # not a ruled line of dashes or underscores
        and not any(MONEY_WORD.match(word["text"]) and word["x1"] > money for word in line)
    )


def _carried_text(lines: list[list[dict[str, Any]]], memory: Memory) -> str:
    """Lines above the first date that line up with the narrations of the page before."""
    text = []
    for line in lines:
        if memory.text_x0 is None or _word_row(line, memory.columns or []):
            break
        if abs(line[0]["x0"] - memory.text_x0) > 2 or not _is_narration(line, memory.columns or []):
            return ""
        text.append(_text(line))
    else:
        return ""  # no transactions on this page
    return "\n".join(text)


def _remember_text_edge(lines: list[list[dict[str, Any]]], memory: Memory) -> None:
    """Where the narrations start, taken from the last line that holds nothing else."""
    columns = memory.columns or []
    memory.text_x0 = None
    seen_row = False
    for line in lines:
        if _word_row(line, columns):
            seen_row = True
        elif seen_row and _is_narration(line, columns):
            memory.text_x0 = line[0]["x0"]


def _centred_rows(lines: list[list[dict[str, Any]]], memory: Memory) -> list[Row] | None:
    """Rows whose narration is centred on the date line, so that half of it is above.

    Returns None if the page is not laid out like that. Between two dates, the lines are
    divided so that every narration is as close to centred as possible.
    """
    columns = memory.columns or []
    rows = [_word_row(line, columns) for line in lines]
    dated = [index for index, row in enumerate(rows) if row]
    if not dated or memory.centred is False:
        return None
    usable = [i for i, line in enumerate(lines) if rows[i] or _is_narration(line, columns)]
    ends, cost = _divide(lines, usable, dated)
    if memory.centred is None:
        if len(dated) > 1 and cost / len(dated) >= 2.5:
            memory.centred = False
        elif len(dated) > 1 and usable[0] < dated[0] and _close_above(lines, usable, dated):
            memory.centred = True
        if not memory.centred:  # narrations of one line fit either way: decide on a later page
            return None
    ends = _one_line_above(lines, usable, dated, ends) or ends
    result = []
    start = 0
    for index, end in zip(dated, ends, strict=True):
        row = dict(rows[index] or {})
        above: Row = {}
        for position in usable[start:end]:
            if position < index:
                _continue_row(above, lines[position], columns)
        for name, text in above.items():
            row[name] = f"{text}\n{row[name]}" if row.get(name) else text
        for position in usable[start:end]:
            if position > index:
                _continue_row(row, lines[position], columns)
        result.append(row)
        start = end
    return result


def _one_line_above(
    lines: list[list[dict[str, Any]]], usable: list[int], dated: list[int], ends: list[int]
) -> list[int] | None:
    """Where each row ends if every narration begins on the one line just above its date and
    goes on below it, however long it is. Some banks print them so: the date then stands
    between the first two lines, not at the middle. Returns None unless the page is like that:
    centred does not fit it, and each date has a line of narration close above it."""

    def top(position: int) -> float:
        return float(lines[usable[position]][0]["top"])

    places = [usable.index(index) for index in dated]
    start, fits = 0, True
    for place, end in zip(places, ends, strict=True):
        middle = (top(start) + top(end - 1)) / 2
        fits = fits and abs(middle - top(place)) < 2 and (end - start > 1 or end == len(usable))
        start = end
    text = [position for position in range(len(usable)) if usable[position] not in dated]
    gaps = sorted(top(b) - top(a) for a, b in pairwise(text) if b == a + 1)
    if fits or len(dated) < 3 or not gaps:
        return None
    pitch = gaps[len(gaps) // 2]
    starts = []
    for number, place in enumerate(places):
        before = places[number - 1] if number else -1
        if place - 1 <= before or not 0 < top(place) - top(place - 1) <= 0.75 * pitch:
            return None
        starts.append(place - 1)
    return [*starts[1:], len(usable)]


def _close_above(lines: list[list[dict[str, Any]]], usable: list[int], dated: list[int]) -> bool:
    """Whether the line above the first date is as near to it as the line below it.
    The end of a narration from the page before is a row's distance away, which is more.
    A first row with nothing below its date shows neither."""
    place = usable.index(dated[0])
    if place + 1 == len(usable) or usable[place + 1] in dated:
        return False
    above, here, below = (lines[usable[place + step]][0]["top"] for step in (-1, 0, 1))
    return bool(here - above <= below - here + 1.5)


def _divide(
    lines: list[list[dict[str, Any]]], usable: list[int], dated: list[int]
) -> tuple[list[int], float]:
    """For each date, where its lines end in `usable`; and the total distance from centred."""
    best: dict[int, tuple[float, list[int]]] = {0: (0.0, [])}
    for number, index in enumerate(dated):
        here = usable.index(index)
        until = usable.index(dated[number + 1]) if number + 1 < len(dated) else len(usable)
        options: dict[int, tuple[float, list[int]]] = {}
        for start, (cost, ends) in best.items():
            for end in range(here + 1, until + 1):
                top, bottom = lines[usable[start]][0]["top"], lines[usable[end - 1]][0]["top"]
                total = cost + abs((top + bottom) / 2 - lines[index][0]["top"])
                if end not in options or total < options[end][0]:
                    options[end] = (total, [*ends, end])
        best = options
    cost, ends = min(best.values(), key=lambda option: option[0])
    return ends, cost


def _word_rows(lines: list[list[dict[str, Any]]], columns: list[Column]) -> Iterator[Row]:
    current: Row | None = None
    last_bottom = 0.0
    for line in lines:
        row = _word_row(line, columns)
        if row:
            if current:
                yield current
            current, last_bottom = row, line[0]["bottom"]
            continue
        height = line[0]["bottom"] - line[0]["top"]
        too_far = line[0]["top"] - last_bottom > 1.5 * height
        if current and (too_far or FOOTER.match(_text(line))):
            yield current
            current = None
        if current:
            _continue_row(current, line, columns, amounts=True)
            last_bottom = line[0]["bottom"]
    if current:
        yield current


def _word_row(line: list[dict[str, Any]], columns: list[Column]) -> Row | None:
    """A transaction starts on a line whose first text, after any serial number, is a date."""
    start = 0
    if parse_date(_text(line[:3])) is None and line[0]["text"].rstrip(".").isdigit():
        start = 1
    dates, position = _leading_dates(line, start)
    if not dates or _is_in_narration(dates[0][0], columns):
        return None
    rest = line[position:]
    if (
        rest
        and TIME.fullmatch(rest[0]["text"])
        and not any(MONEY_WORD.match(w["text"]) for w in rest)
    ):
        return None  # the date and time of printing, with no figure after it
    row: Row = {}
    for word, text in dates:
        name = _nearest(word, [c for c in columns if c.field in ("date", "value_date")])
        row.setdefault(name if name not in row else "date", text)
    _place_words(row, line[position:], columns)
    return row


def _is_in_narration(word: dict[str, Any], columns: list[Column]) -> bool:
    """A wrapped narration can have a line that starts with a date."""
    text = next((c for c in columns if c.field == "description"), None)
    days = [_gap(word, c) for c in columns if c.field in ("date", "value_date")]
    return text is not None and bool(days) and _gap(word, text) < min(days)


def _leading_dates(
    line: list[dict[str, Any]], position: int
) -> tuple[list[tuple[dict[str, Any], str]], int]:
    dates = []
    while size := _date_size(line, position):
        words = line[position : position + size]
        dates.append(({"x0": words[0]["x0"], "x1": words[-1]["x1"]}, _text(words)))
        position += size
    return dates, position


def _date_size(line: list[dict[str, Any]], position: int) -> int:
    """How many words from here form a date: 1 for 01/02/2025, 3 for 1 Feb 2025."""
    for size in (1, 3):
        words = line[position : position + size]
        if len(words) == size and parse_date(_text(words)):
            return size
    return 0


def _place_words(row: Row, words: list[dict[str, Any]], columns: list[Column]) -> None:
    money = [column for column in columns if column.field in MONEY_FIELDS]
    money_from = min(column.x0 for column in money) - 45
    text: list[dict[str, Any]] = []
    last_money = ""
    index = 0
    while index < len(words):
        word = words[index]
        if MONEY_WORD.match(word["text"]) and word["x1"] > money_from:
            last_money = _nearest(word, [c for c in money if c.field not in row])
            if last_money:
                row[last_money] = word["text"]
        elif last_money and word["text"].lower().strip("().") in ("cr", "dr"):
            type_column = next((c for c in columns if c.field == "type"), None)
            is_type = type_column and _gap(word, type_column) < 3
            name = "type" if is_type else last_money
            row[name] = row.get(name, "") + word["text"]
        elif size := _value_date_size(row, words, index, columns):
            row["value_date"] = _text(words[index : index + size])
            index += size - 1
        elif not (word["x1"] > money_from and CURRENCY.match(word["text"])):
            text.append(word)
        index += 1
    _place_text(row, text, columns)


def _value_date_size(
    row: Row, words: list[dict[str, Any]], index: int, columns: list[Column]
) -> int:
    column = next((c for c in columns if c.field == "value_date"), None)
    if column is None or "value_date" in row or _gap(words[index], column) > 25:
        return 0
    return _date_size(words, index)


def _continue_row(
    row: Row, line: list[dict[str, Any]], columns: list[Column], amounts: bool = False
) -> None:
    """Add a further line to a row. With `amounts`, a row that has no amount yet takes the
    amounts of this line: some statements print them a line below the date."""
    extra: Row = {}
    if amounts and not any(row.get(name) for name in MONEY_FIELDS):
        _place_words(extra, line, columns)
    else:
        _place_text(extra, line, columns)
    for name, text in extra.items():
        row[name] = f"{row[name]}\n{text}" if row.get(name) and name not in MONEY_FIELDS else text


def _place_text(row: Row, words: list[dict[str, Any]], columns: list[Column]) -> None:
    ref = next((c for c in columns if c.field == "ref"), None)
    kind = next((c for c in columns if c.field == "type"), None)
    for word in words:
        centre = (word["x0"] + word["x1"]) / 2
        has_digit = any(char.isdigit() for char in word["text"])
        name = "description"
        if (
            kind
            and _gap(word, kind) < 3
            and word["text"].lower().strip(".") in ("cr", "dr", "c", "d")
        ):
            name = "type"
        elif ref and has_digit and ref.x0 - 12 <= centre <= ref.x1 + 12:
            name = "ref"
        row[name] = f"{row.get(name, '')} {word['text']}".strip()


def _gap(word: dict[str, Any], column: Column) -> float:
    return float(max(column.x0 - word["x1"], word["x0"] - column.x1, 0))


def _nearest(word: dict[str, Any], columns: list[Column]) -> str:
    """The column whose left edge, right edge or centre lines up best with the word."""

    def distance(column: Column) -> float:
        left, right = abs(word["x0"] - column.x0), abs(word["x1"] - column.x1)
        return float(min(left, right, abs(word["x0"] + word["x1"] - column.x0 - column.x1) / 2))

    return min(columns, key=distance).field or "" if columns else ""
