"""The account holder's name and address, found by where they are printed on the page."""

import re
from dataclasses import dataclass
from typing import Any

Line = list[dict[str, Any]]
PINCODE = re.compile(r"(?<!\d)[1-8]\d{5}(?!\d)")
LABEL = re.compile(
    r"^(?![CSDW]/?O\b)(?!.*\bPIN\b)[A-Za-z][A-Za-z ./()']{2,30}:|\b(ifsc|micr|cif)\b", re.I
)
COLUMN_HEADING = re.compile(r"^(customer id|cust(omer)? no|cif( no| id)?|holder type)\.?$", re.I)
NAME_AND_ADDRESS = re.compile(r"^name (&|and) address ?:?$", re.I)
ADDRESS_LABEL = re.compile(r"^(customer'?s? )?address$", re.I)
MAX_ADDRESS_LINES = 8
LINE_GAP = 18  # lines of one address are never further apart


@dataclass
class Segment:
    """Words printed together, apart from the rest of their line."""

    left: float
    top: float
    text: str


def find_details(lines: list[Line]) -> dict[str, str]:
    segments = [segment for line in lines for segment in _segments(line)]
    blocks = _blocks(segments)
    details = {}
    if under := _under_one_label(segments):
        return {"Holder": under[0].text, "Address block": _join(under)}
    if name := _labelled_name(segments, blocks):
        details["Holder"] = name
    if address := _labelled_address(lines, segments, blocks):
        details["Address block"] = address
    elif block := _pincode_block(blocks):
        heading = _heading_lines(block)
        details["Address block"] = _join(block)
        details["Address heading"] = _join(block[:heading])
    return details


def _under_one_label(segments: list[Segment]) -> list[Segment]:
    """The lines under "Name & Address", which heads both: the name, then the address."""
    label = next((s for s in segments if NAME_AND_ADDRESS.match(s.text)), None)
    if label is None:
        return []
    below = sorted(
        (s for s in segments if abs(s.left - label.left) < 3 and s.top > label.top),
        key=lambda s: s.top,
    )
    found: list[Segment] = []
    last, step = label.top, 0.0
    for segment in below:
        gap = segment.top - last
        if gap > 2 * LINE_GAP or (step and gap > 1.5 * step) or len(found) == MAX_ADDRESS_LINES:
            break
        found.append(segment)
        last, step = segment.top, step or gap
    return found if len(found) > 1 else []


def _segments(line: Line) -> list[Segment]:
    segments: list[Segment] = []
    edge = 0.0
    for word in line:
        if segments and word["x0"] - edge <= 10:
            segments[-1].text += f" {word['text']}"
        else:
            segments.append(Segment(word["x0"], word["top"], word["text"]))
        edge = word["x1"]
    return segments


def _join(block: list[Segment]) -> str:
    return " ".join(segment.text for segment in block)


def _blocks(segments: list[Segment]) -> list[list[Segment]]:
    """Segments under each other with one left edge. A label ends the block."""
    blocks: list[list[Segment]] = []
    for segment in segments:
        if LABEL.search(segment.text):
            continue
        for block in blocks:
            last = block[-1]
            if abs(last.left - segment.left) < 3 and 0 < segment.top - last.top < LINE_GAP - 1:
                block.append(segment)
                break
        else:
            blocks.append([segment])
    return blocks


def _pincode_block(blocks: list[list[Segment]]) -> list[Segment] | None:
    """The leftmost one: the branch's address is printed to the right of the customer's."""
    found = [
        block
        for block in blocks
        if 2 <= len(block) <= MAX_ADDRESS_LINES
        and PINCODE.search(_join(block))
        and re.search("[A-Za-z]{3}", _join(block))
    ]
    return min(found, key=lambda block: block[0].left, default=None)


def _heading_lines(block: list[Segment]) -> int:
    """How many lines the name takes: they are closer together than those of the address."""
    gaps = [after.top - before.top for before, after in zip(block, block[1:], strict=False)]
    usual = max(gaps)
    return 1 + next((i for i, gap in enumerate(gaps) if gap > usual - 2), 0)


def _labelled_name(segments: list[Segment], blocks: list[list[Segment]]) -> str:
    """A long name takes two lines, above and below the level of its label."""
    label = next((segment for segment in segments if segment.text == "Name"), None)
    if label is None:
        return ""
    row = [s for s in segments if abs(s.top - label.top) <= 3 and s.left > label.left]
    if any(COLUMN_HEADING.match(segment.text) for segment in row):
        # "Name" heads a column of a small table: the name is the cell under it.
        under = [
            s
            for s in segments
            if abs(s.left - label.left) < 3 and 0 < s.top - label.top < 2.5 * LINE_GAP
        ]
        return min(under, key=lambda s: s.top).text if under else ""
    beside = [
        block
        for block in blocks
        if block[0].left > label.left + 20
        and block[0].top - 4 <= label.top <= block[-1].top + 4
        and len(block) <= 3
    ]
    return _join(min(beside, key=lambda block: block[0].left)) if beside else ""


def _labelled_address(
    lines: list[Line], segments: list[Segment], blocks: list[list[Segment]]
) -> str:
    label = next((segment for segment in segments if ADDRESS_LABEL.match(segment.text)), None)
    if label is None:
        return ""
    middle = max(word["x1"] for line in lines for word in line) / 2
    beside = [s for s in segments if abs(s.top - label.top) <= 3 and label.left < s.left < middle]
    if not beside or label.left > middle:
        return ""
    value = beside[0]
    block = next((block for block in blocks if value in block), [value])
    if block[0] is not value:  # centred on its label
        return _join(block)
    text, last = [value.text], value.top
    for line in lines:
        words = [word["text"] for word in line if word["x0"] < middle]
        if not words or line[0]["top"] <= last:
            continue
        if line[0]["top"] - last > LINE_GAP or LABEL.search(" ".join(words)):
            break
        text.append(" ".join(words))
        last = line[0]["top"]
    return " ".join(text)
