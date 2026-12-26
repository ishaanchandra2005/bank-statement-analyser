"""The "Probable Bounce EMI Transactions" part of the EMI Bounce sheet.

Instalments with the same wording and the same amount form a group. A month without one,
between the first and the last month of its group, is a probable bounce.
"""

import re
from collections import defaultdict
from collections.abc import Callable
from typing import NamedTuple

from app.workbook.rows import AccountData, Row

LEFT_OUT = {"nach", "ach", "achdr", "dr", "cr", "tfr", "mandate"}
CHARGE = re.compile(r"chrg|charge|chg|ret|rtn|bounce|insuf")
OTHER_CHARGE = re.compile(r"\bsms\b|cash trans|email|recharge")


class Gap(NamedTuple):
    group: str
    narration: str
    month: str
    charged: bool  # whether a bounce charge was taken in that month


def clean_narration(text: str) -> str:
    words = re.sub(r"[^a-z0-9]+", " ", text.lower()).split()
    return " ".join(w for w in words if not re.search(r"\d", w) and w not in LEFT_OUT)


def _is_charge(row: Row) -> bool:
    text = row.text.lower()
    return (
        row.amount < 0
        and row.code in ("TF_01", "OO_14", "OO_15")
        and bool(CHARGE.search(text))
        and not OTHER_CHARGE.search(text)
    )


def probable_bounces(account: AccountData, is_emi: Callable[[Row], bool]) -> list[Gap]:
    groups: dict[tuple[str, int], set[str]] = defaultdict(set)
    sizes: dict[tuple[str, int], int] = defaultdict(int)
    for row in filter(is_emi, account.rows):
        key = clean_narration(row.text), -row.amount
        groups[key].add(row.month)
        sizes[key] += 1
    charged = {row.month for row in account.rows if _is_charge(row)}
    repeated = sorted(key for key, size in sizes.items() if size > 1)
    return [
        Gap(f"EMI_GRP_{number:03}", key[0], month, month in charged)
        for number, key in enumerate(repeated, 1)
        for month in account.months
        if min(groups[key]) < month < max(groups[key]) and month not in groups[key]
    ]
