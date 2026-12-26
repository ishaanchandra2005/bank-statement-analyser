"""The stored report, in the form the Excel sheets need it. Money is in paise."""

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import cached_property, lru_cache
from typing import Any

from app.pipeline.analytics import full_months, month_bounds, month_of, months_between
from app.settings import BACKEND_DIR

Json = dict[str, Any]

# Left out of "net" credits and debits, and listed on their own sheet
EXCLUDED = {"LO_05", "II_03", "FA_01", "OO_04", "RE_23", "TF_03"}
EXCLUDED_GROUPS = ("CB_", "PB_")


@lru_cache
def category_names() -> dict[str, str]:
    path = BACKEND_DIR / "config" / "category_codes.json"
    return {code: category["name"] for code, category in json.loads(path.read_text()).items()}


@dataclass(frozen=True)
class Row:
    id: str
    day: date
    amount: int  # negative for money going out
    balance: int | None
    text: str
    code: str
    mode: str
    party: str

    @property
    def month(self) -> str:
        return month_of(self.day)

    @property
    def category(self) -> str:
        return category_names().get(self.code, self.code)

    @property
    def excluded(self) -> bool:
        return self.code in EXCLUDED or self.code.startswith(EXCLUDED_GROUPS)

    @property
    def is_net_debit(self) -> bool:
        """CRIF lists outgoing reversals as excluded but still counts them here."""
        return self.amount < 0 and (self.code == "OO_04" or not self.excluded)


@dataclass
class AccountData:
    number: str
    bank: str  # CRIF's short name, such as "sbi"
    profile: dict[str, str]
    rows: list[Row]
    details: Json  # this account's part of the analytics
    statements: list[Json] = field(default_factory=list)

    @property
    def kind(self) -> str:
        return self.profile["accountType"]

    @property
    def title(self) -> str:
        return f"Bank: {self.bank} | Account: {self.number} | Account Type: {self.kind}"

    @property
    def account_id(self) -> str:
        return f"{self.number}-{self.kind}"

    @cached_property
    def has_salary(self) -> bool:
        """CRIF gives no trade figures, buyers or suppliers for a customer who has a salary."""
        return any(row.code == "RE_05" for row in self.rows)

    @cached_property
    def start(self) -> date:
        return min(row.day for row in self.rows)

    @cached_property
    def end(self) -> date:
        return max(row.day for row in self.rows)

    @cached_property
    def months(self) -> list[str]:
        return months_between(self.start, self.end)

    @cached_property
    def full_months(self) -> list[str]:
        return full_months(self.start, self.end)

    @cached_property
    def by_month(self) -> dict[str, list[Row]]:
        return {month: [row for row in self.rows if row.month == month] for month in self.months}

    @cached_property
    def balances(self) -> dict[date, int]:
        """What was left at the end of each day; a day without transactions keeps the last one."""
        closing = {row.day: row.balance for row in self.rows if row.balance is not None}
        result, held = {}, 0
        for offset in range((self.end - self.start).days + 1):
            day = self.start + timedelta(days=offset)
            held = closing.get(day, held)
            result[day] = held
        return result

    def month_balances(self, month: str) -> list[int]:
        first, last = month_bounds(month)
        return [held for day, held in self.balances.items() if first <= day <= last]


def total(rows: Iterable[Row]) -> int:
    return sum(row.amount for row in rows)


def money(paise: float) -> float:
    return round(paise / 100, 2)


def month_label(month: str) -> str:
    return month_bounds(month)[0].strftime("%b-%Y")
