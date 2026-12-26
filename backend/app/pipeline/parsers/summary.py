"""Figures that a statement prints about itself: opening and closing balance, total debits and
credits. They are compared with what was read, as a check that does not depend on the rows."""

import re

from app.pipeline.parsers.values import signed_money
from app.pipeline.statement import Txn

LABELS = {
    "opening": r"opening\s+bal(?:ance)?",
    "closing": r"closing\s+bal(?:ance)?",
    "debits": r"total\s+(?:debits?|withdrawals?|dr)\b\.?(?:\s+amount)?",
    "credits": r"total\s+(?:credits?|deposits?|cr)\b\.?(?:\s+amount)?",
}
LABEL = re.compile("|".join(f"(?P<{name}>{pattern})" for name, pattern in LABELS.items()), re.I)
FIGURE = re.compile(r"[-+]?\(?\d[\d,]*\.\d{2}\)?-?(?:\s?\(?(?:cr|dr)\b\.?\)?)?", re.I)


def is_summary_line(text: str) -> bool:
    return bool(LABEL.search(text))


def printed_figures(lines: list[str]) -> dict[str, list[int]]:
    """Each label with the figures printed straight after it, in paise."""
    found: dict[str, list[int]] = {}
    for line in lines:
        labels = list(LABEL.finditer(line))
        ends = [label.start() for label in labels[1:]] + [len(line)]
        for label, end in zip(labels, ends, strict=True):
            figure = FIGURE.search(line, label.end(), end)
            value = signed_money(figure.group()) if figure else None
            if value is not None and label.lastgroup:
                found.setdefault(label.lastgroup, []).append(value)
    return found


def disagreements(txns: list[Txn], figures: dict[str, list[int]]) -> list[str] | None:
    """Labels whose printed figure differs from the rows read; None if nothing can be compared.

    A figure printed on every page counts if any of them fits, or if they add up to it.
    """
    first, last = txns[0], txns[-1]
    read: dict[str, int | None] = {
        "opening": None if first.balance is None else first.balance - first.amount,
        "closing": last.balance,
        "debits": -sum(txn.amount for txn in txns if txn.amount < 0),
        "credits": sum(txn.amount for txn in txns if txn.amount > 0),
    }
    compared, wrong = 0, []
    for label, printed in figures.items():
        value = read[label]
        if value is None:
            continue
        compared += 1
        totals = label in ("debits", "credits")
        options = {abs(item) for item in printed} if totals else set(printed)
        if value not in options and not (totals and value == sum(map(abs, printed))):
            wrong.append(label)
    return wrong if compared else None
