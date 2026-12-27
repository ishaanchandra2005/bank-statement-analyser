"""The "Soft Indicators" of the Fraud Indicators sheet.

The names and descriptions are CRIF's. The rules follow those descriptions, with limits chosen
to agree with the results in CRIF's own files. An indicator without a rule here never shows
"Yes": CRIF did not raise it in any of the files compared, or its rule could not be worked out.
"""

import json
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache

from app.settings import BACKEND_DIR
from app.workbook.cash_flow import is_atm, is_cash_deposit
from app.workbook.rows import AccountData, Row, total

LAKH = 100_000_00
FIXED_HOLIDAYS = {(1, 26), (8, 15), (10, 2)}  # the national holidays
CHEQUE = re.compile(r"\b(chq|cheque|clg)\b", re.I)
CHEQUE_NUMBER = re.compile(r"\bchq\s*:?\s*\d", re.I)
FEW = 5
FEW_CREDITS = 20


@dataclass
class Finding:
    name: str
    description: str
    triggered: bool = False
    count: int = 0
    rows: list[Row] = field(default_factory=list)
    days: list[date] = field(default_factory=list)  # for a limit per day
    months: list[str] = field(default_factory=list)


@lru_cache
def _indicators() -> list[tuple[str, str]]:
    path = BACKEND_DIR / "config" / "fraud_indicators.json"
    return [(name, description) for name, description in json.loads(path.read_text())]


def is_holiday(day: date) -> bool:
    """Sundays, the second and fourth Saturday, and national holidays."""
    saturday = day.weekday() == 5 and (day.day - 1) // 7 in (1, 3)
    return day.weekday() == 6 or saturday or (day.month, day.day) in FIXED_HOLIDAYS


def _is_round(row: Row, step: int = 100) -> bool:
    return row.amount % (step * 100) == 0


def _days_above(rows: list[Row], limit: int) -> list[date]:
    days: dict[date, int] = defaultdict(int)
    for row in rows:
        days[row.day] += abs(row.amount)
    return sorted(day for day, amount in days.items() if amount > limit)


Rows = list[Row]
Check = Callable[[AccountData], Rows | list[date] | list[str] | int | bool]


def _salaries(account: AccountData) -> Rows:
    return [row for row in account.rows if row.code == "RE_05"]


def _cash_in(account: AccountData) -> Rows:
    return [row for row in account.rows if is_cash_deposit(row)]


def _equal_totals(account: AccountData) -> bool:
    credits = [row for row in account.rows if row.amount > 0]
    debits = [row for row in account.rows if row.amount < 0]
    return total(credits) == -total(debits) or len(credits) == len(debits)


def _balance_breaks(account: AccountData) -> Rows:
    rows = account.rows
    return [
        row
        for before, row in zip(rows, rows[1:], strict=False)
        if before.balance is not None
        and row.balance is not None
        and before.balance + row.amount != row.balance
    ]


def _debits_after_salary(account: AccountData) -> Rows:
    """Debits on the day of a salary that take at least 80% of it."""
    lowest: dict[date, int] = {}
    for salary in _salaries(account):
        lowest[salary.day] = min(salary.amount, lowest.get(salary.day, salary.amount))
    return [
        row
        for row in account.rows
        if row.amount < 0 and row.day in lowest and -row.amount >= 0.8 * lowest[row.day]
    ]


def _odd_salaries(account: AccountData) -> Rows:
    """Whole thousands, or paid on a holiday. CRIF does not count Sundays here."""
    return [
        row
        for row in _salaries(account)
        if _is_round(row, 1000) or (is_holiday(row.day) and row.day.weekday() != 6)
    ]


def _odd_atm(row: Row) -> bool:
    """CRIF goes by the word ATM, so a branch called "ATM service branch" counts as well."""
    text = row.text.lower()
    return (
        row.amount <= -100_00
        and not _is_round(row)
        and row.mode not in ("UPI", "POS")
        and bool(re.search(r"\batm\b", text))
        and not re.search(r"\bamc\b|usage charge|\bcharges\b|chrg\b|\bgst\b", text)
    )


def _above_highest_salary(account: AccountData) -> Rows:
    salaries = _salaries(account)
    highest = max((row.amount for row in salaries), default=0)
    return [row for row in _cash_in(account) if row.amount > highest] if salaries else []


def _more_cash_than_salary(account: AccountData) -> Rows:
    salaries, cash = _salaries(account), _cash_in(account)
    more = len(cash) > len(salaries) and total(cash) > total(salaries)
    return cash if salaries and more else []


def _irregular_salary(account: AccountData) -> list[str]:
    """A month was skipped between two salaries. CRIF then lists every month."""
    paid = {row.month for row in _salaries(account)}
    skipped = [m for m in account.months if paid and min(paid) < m < max(paid) and m not in paid]
    return account.months if skipped else []


def _quiet_months(account: AccountData) -> list[str]:
    return [month for month, rows in account.by_month.items() if 0 < len(rows) < FEW]


def _same_narration(account: AccountData) -> Rows:
    groups: dict[str, Rows] = defaultdict(list)
    for row in _salaries(account):
        groups[row.text.lower()].append(row)
    return [row for rows in groups.values() if len(rows) > 1 for row in rows]


def _is_new_account(account: AccountData) -> bool:
    opened = account.profile.get("accountOpeningDate") or ""
    try:
        return (account.end - date.fromisoformat(opened)).days < 365
    except ValueError:
        return False


def _only_atm(account: AccountData) -> bool:
    for month in account.months[-3:]:
        debits = [row for row in account.by_month[month] if row.amount < 0]
        if debits and all(map(is_atm, debits)):
            return True
    return False


def _share_of_cash(account: AccountData) -> float:
    cash = sum(is_cash_deposit(row) or is_atm(row) or row.code == "OO_02" for row in account.rows)
    return cash / len(account.rows)


def _cash_credit_heavy(account: AccountData) -> bool:
    credits = [row for row in account.rows if row.amount > 0]
    cash = _cash_in(account)
    return total(cash) > total(credits) / 2 or len(cash) > len(account.rows) / 2


def _where(rule: Callable[[Row], bool]) -> Check:
    return lambda account: [row for row in account.rows if rule(row)]


def _overdrawn(account: AccountData) -> int:
    return sum(held < 0 for held in account.balances.values()) if account.kind == "SAVINGS" else 0


CHECKS: dict[str, Check] = {
    "Equal Credit Debit": _equal_totals,
    "Salary Credit Amount remains unchanged over extended period": lambda a: (
        len(a.full_months) >= 12 and len({row.amount for row in _salaries(a)}) == 1
    ),
    "Amount-Balance Mismatches": _balance_breaks,
    "Cash Deposit On Holidays": _where(lambda r: is_cash_deposit(r) and is_holiday(r.day)),
    "Suspicious ATM Withdrawals": _where(_odd_atm),
    "Negative EOD Balance": _overdrawn,
    "Chq Withdrawal On holiday": _where(
        lambda r: r.code == "OO_02" and bool(CHEQUE.search(r.text)) and is_holiday(r.day)
    ),
    "Imps Debits whose cumulative sum on a day exceeds threshold value": lambda a: _days_above(
        [r for r in a.rows if r.mode == "IMPS" and r.amount < 0], 5 * LAKH
    ),
    "Majority of transactions in round figures": lambda a: (
        sum(map(_is_round, a.rows)) >= 0.7 * len(a.rows)
    ),
    "Upi Transactions Above Threshold": lambda a: _days_above(
        [r for r in a.rows if r.mode == "UPI" and r.amount < 0], LAKH
    ),
    "Account with Low vintage": _is_new_account,
    "Immediate big debit after Salary credit": _debits_after_salary,
    "Cash Credit Above 50 Percentage": _cash_credit_heavy,
    "Cash deposit higher than maximum salary": _above_highest_salary,
    "Irregular Salary Credits": _irregular_salary,
    "Only cash transactions": lambda a: _share_of_cash(a) > 0.5,
    "Suspicious Salary Credits": _odd_salaries,
    "More and frequent Cash Deposits than Salary": _more_cash_than_salary,
    "Neft Imps with cheque number": _where(
        lambda r: r.mode in ("NEFT", "IMPS") and bool(CHEQUE_NUMBER.search(r.text))
    ),
    "Low Transactions": _quiet_months,
    "Irregular Transactions": lambda a: sum(r.amount > 0 for r in a.rows) < FEW_CREDITS,
    "Only ATM debits seen in any of the last three months": _only_atm,
    "Salary Xns With Same Narration": _same_narration,
    "Suspicious mode of salary": _where(
        lambda r: (
            r.code == "RE_05"
            and (r.mode in ("IMPS", "MPAY", "CHEQUE") or bool(CHEQUE_NUMBER.search(r.text)))
        )
    ),
}


def soft_indicators(account: AccountData) -> list[Finding]:
    findings = []
    for name, description in _indicators():
        result = CHECKS[name](account) if name in CHECKS else False
        found = result if isinstance(result, list) else []
        rows = [item for item in found if isinstance(item, Row)]
        days = [item for item in found if isinstance(item, date)]
        count = result if type(result) is int else len(found)
        months = [item for item in found if isinstance(item, str)]
        findings.append(Finding(name, description, bool(result), count, rows, days, months))
    return findings
