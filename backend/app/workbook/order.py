"""The order in which CRIF lists categories.

It keeps them in Java hash maps keyed by category code, one per month, and writes them out in
whatever order the map gives. The same order comes out if the map is imitated.
"""

from collections.abc import Iterable

from app.workbook.rows import Row


def _hash(key: str) -> int:
    value = 0
    for char in key:
        value = (31 * value + ord(char)) & 0xFFFFFFFF
    return value ^ (value >> 16)


def java_order(keys: Iterable[str]) -> list[str]:
    """The order of a java.util.HashMap into which the keys were put one by one."""
    unique = list(dict.fromkeys(keys))
    size = 16
    while len(unique) > size * 0.75:
        size *= 2
    return sorted(unique, key=lambda key: _hash(key) & (size - 1))


def category_order(rows: list[Row]) -> tuple[list[str], list[str]]:
    """The codes in the order of the table for the whole period, and of the one per month."""
    months: dict[str, list[str]] = {}
    for row in rows:
        months.setdefault(row.month, []).append(row.code)
    monthly: list[str] = []
    for month in sorted(months, reverse=True):
        newest_first = list(dict.fromkeys(months[month]))[::-1]
        monthly += [code for code in java_order(newest_first) if code not in monthly]
    return java_order(monthly[::-1]), monthly
