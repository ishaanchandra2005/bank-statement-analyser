"""The analytics part of the JSON, using the same field names as the CRIF report.

The formulas follow CRIF's output, checked figure by figure against a real report:
expenses are negative, loan disbursals count as income, and averages divide by the
number of days / 30. Only transfers with related entities named by the user are left out.
"""

import calendar
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from datetime import date, timedelta
from statistics import mean, median, stdev
from typing import Any

from app.pipeline.narration import LOAN_DISBURSAL, LOAN_INSTALMENT, REVERSAL
from app.pipeline.statement import Account, Txn

BOUNCES = ("CB_", "PB_")
CARD_SETTLEMENT = "LO_01"
SAME_WORDS = 6  # descriptions that begin with the same words are one recurring group
Json = dict[str, Any]
CASH_DEPOSIT, CASH_WITHDRAWAL = "RE_15", "OO_01"
DAYS_PER_MONTH = 30


def rupees(paise: float) -> float:
    return round(paise / 100, 2)


def ratio(part: float, whole: float) -> float:
    return round(part / whole, 2) if whole else 0.0


def month_of(day: date) -> str:
    return day.strftime("%Y-%m")


def months_between(start: date, end: date) -> list[str]:
    count = (end.year - start.year) * 12 + end.month - start.month + 1
    return [
        f"{start.year + (start.month - 1 + i) // 12}-{(start.month - 1 + i) % 12 + 1:02d}"
        for i in range(count)
    ]


def month_bounds(month: str) -> tuple[date, date]:
    year, number = map(int, month.split("-"))
    return date(year, number, 1), date(year, number, calendar.monthrange(year, number)[1])


def counts_as_flow(txn: Txn) -> bool:
    return not txn.related and not txn.bounced


def _from_bank(accounts: list[Account]) -> bool:
    """CRIF's "Pdf Analytics" counts months and bounces differently from its "Consent" product."""
    return not any(account.profile.aggregator for account in accounts)


def _month_count(start: date, end: date, bank: bool) -> int:
    """What the monthly averages are divided by."""
    if not bank:
        return round(months_in(start, end))
    months = len(months_between(start, end))
    return max(1, months - (start.day > 1))


def _whole_months(start: date, end: date, bank: bool) -> list[str]:
    """For a bank's own statement, a month that starts or ends the statement is not whole."""
    months = full_months(start, end)
    if not bank:
        return months
    return [m for m in months if start < month_bounds(m)[0] and month_bounds(m)[1] < end]


def _full_month_count(start: date, end: date, bank: bool) -> int:
    months = full_months(start, end)
    return sum(month_bounds(month)[1] < end for month in months) if bank else len(months)


def months_in(start: date, end: date) -> float:
    return max(1.0, ((end - start).days + 1) / DAYS_PER_MONTH)


def full_months(start: date, end: date) -> list[str]:
    """The calendar months that lie wholly inside the period."""
    return [
        month
        for month in months_between(start, end)
        if start <= month_bounds(month)[0] and month_bounds(month)[1] <= end
    ]


def daily_balances(accounts: list[Account], start: date, end: date) -> dict[date, int]:
    """End-of-day balance summed over the accounts that print one."""
    totals = {start + timedelta(days=i): 0 for i in range((end - start).days + 1)}
    for account in accounts:
        rows = [txn for txn in account.txns if txn.balance is not None]
        if not rows:
            continue
        closing = {txn.booking_date: txn.balance or 0 for txn in rows}
        balance = (rows[0].balance or 0) - rows[0].amount
        for day in totals:
            balance = closing.get(day, balance)
            totals[day] += balance
    return totals


def build_analytics(accounts: list[Account]) -> Json:
    txns = [txn for account in accounts for txn in account.txns]
    start, end = min(a.start for a in accounts), max(a.end for a in accounts)
    months = months_between(start, end)
    bank = _from_bank(accounts)
    for txn in txns:
        txn.bounced = bank and txn.category.startswith(BOUNCES)
    balances = daily_balances(accounts, start, end)
    monthly = [_month(month, txns, balances, start, end) for month in months]
    return {
        "base": {"subject": _subject(accounts, txns, start, end)},
        "identity": {"verification": "none", "soleTrader": False},
        "risk": _risk(txns, start, end, bank),
        "cashFlow": {
            "monthlyAnalysis": monthly[::-1],  # newest first
            "periodAnalysis": _period(txns, start, end, bank),
            "insights": _insights(accounts, txns, monthly, start, end),
        },
    }


# --- base ---


def _data_period(start: date, end: date, bank: bool) -> Json:
    return {
        "startDate": start.isoformat(),
        "endDate": end.isoformat(),
        "daysCount": (end - start).days + 1,
        "fullMonthCount": _full_month_count(start, end, bank),
    }


def _balance_kpi(balances: dict[date, int]) -> Json:
    values = list(balances.values())
    return {
        "totalBalanceAmount": rupees(values[-1]),
        "averageBalanceAmount": rupees(mean(values)),
        "medianBalanceAmount": rupees(median(values)),
        "minBalanceAmount": rupees(min(values)),
        "maxBalanceAmount": rupees(max(values)),
    }


def _combined_balance(accounts: list[Account]) -> Json:
    """Totals and averages add up across accounts; the extremes are those of any one account."""
    parts = [_balance_kpi(daily_balances([a], a.start, a.end)) for a in accounts]
    combined = {key: round(sum(part[key] for part in parts), 2) for key in parts[0]}
    combined["minBalanceAmount"] = min(part["minBalanceAmount"] for part in parts)
    combined["maxBalanceAmount"] = max(part["maxBalanceAmount"] for part in parts)
    return combined


def _counts(txns: list[Txn], divisor: float = 1) -> Json:
    income = sum(txn.amount > 0 for txn in txns)
    expenses = len(txns) - income
    return {
        "total": round(len(txns) / divisor),
        "income": round(income / divisor),
        "expenses": round(expenses / divisor),
    }


def _kpi(txns: list[Txn], balance: Json, months: float) -> Json:
    return {
        "balance": balance,
        "periodTransactionsCount": _counts(txns),
        "monthlyTransactionsCount": _counts(txns, months),
    }


def _subject(accounts: list[Account], txns: list[Txn], start: date, end: date) -> Json:
    banks: dict[str, list[Account]] = defaultdict(list)
    for account in accounts:
        banks[account.profile.bank].append(account)
    months = months_in(start, end)
    return {
        "subjectId": "",
        "dataPeriod": _data_period(start, end, _from_bank(accounts)),
        "kpi": {
            "countriesCount": 1,
            "providersCount": len(banks),
            "accountsCount": len(accounts),
            "significantAccountsCount": len(accounts),
            **_kpi(txns, _combined_balance(accounts), months),
        },
        "connections": [_connection(bank, group, end, len(txns)) for bank, group in banks.items()],
    }


def _connection(bank: str, accounts: list[Account], end: date, total: int) -> Json:
    start, last = min(a.start for a in accounts), max(a.end for a in accounts)
    txns = [txn for account in accounts for txn in account.txns]
    details = [_account(account, end, total) for account in accounts]
    kpi = _kpi(txns, _combined_balance(accounts), months_in(start, last))
    bank_statement = _from_bank(accounts)
    return {
        "connectionId": bank,
        "dataPeriod": _data_period(start, last, bank_statement),
        "kpi": {
            "accountsCount": len(accounts),
            "significantAccountsCount": len(accounts),
            "maximumSignificanceIndex": max(a["kpi"]["significanceIndex"] for a in details),
            **kpi,
        },
        "accounts": details,
    }


def _account(account: Account, end: date, total: int) -> Json:
    start, last = account.start, account.end
    dates = [txn.booking_date for txn in account.txns]
    months = months_in(start, last)
    balances = daily_balances([account], start, last)
    return {
        "accountId": account.account_id,
        "warnings": {"withoutTransactions": False},
        "dataPeriod": _data_period(start, last, not account.profile.aggregator),
        "kpi": {
            **_kpi(account.txns, _balance_kpi(balances), months),
            "significanceIndex": _significance(account, months, total),
            "newestTransactionDays": (end - max(dates)).days,
            "oldestTransactionDays": (end - min(dates)).days,
            "overdraft": _overdraft(
                list(balances.values()), 0 if account.profile.aggregator else -1
            ),
        },
    }


def _significance(account: Account, months: float, total: int) -> int:
    """The share of all transactions, or for a bank's own statement a mark from 0 to 5. CRIF does
    not say how it sets the mark; this follows what its files show most often."""
    if account.profile.aggregator:
        return round(100 * len(account.txns) / total)
    if months <= 2:
        return 0
    monthly = len(account.txns) / months
    return 2 if monthly < 11 else 3 if monthly < 115 else 4


def _overdraft(balances: list[int], highest: int = 0) -> Json:
    """For an aggregator's statement CRIF also counts a day that ends at exactly zero.
    It never sets the credit limit flag."""
    if not (empty := [value for value in balances if value <= highest]):
        return {"flagCreditLimit": False}
    longest = run = 0
    for value in balances:
        run = run + 1 if value <= highest else 0
        longest = max(longest, run)
    return {
        "balanceBelowZeroDays": len(empty),
        "averageBalanceBelowZeroAmount": rupees(mean(empty)),
        "longestIntervalBelowZeroDays": longest,
        "flagCreditLimit": False,
        "daysBelowZeroOverPeriodRatio": round(len(empty) / len(balances), 2),
    }


# --- risk ---


def _totals(txns: list[Txn], months: float) -> Json:
    amount = sum(txn.amount for txn in txns)
    return {
        "periodTotalTransactionsAmount": rupees(amount),
        "periodTotalTransactionsCount": len(txns),
        "monthlyAverageTransactionsAmount": rupees(amount / months),
        "monthlyAverageTransactionsCount": round(len(txns) / months),
    }


def _risk(txns: list[Txn], start: date, end: date, bank: bool) -> Json:
    """As in CRIF's output, a part with no transactions is left out."""
    income = sum(t.amount for t in txns if t.amount > 0 and counts_as_flow(t))
    expenses = sum(t.amount for t in txns if t.amount < 0 and counts_as_flow(t))
    days = (end - start).days + 1
    months = days / DAYS_PER_MONTH if bank else months_in(start, end)
    calendar = {month_of(txn.booking_date) for txn in txns}
    whole = set(_whole_months(start, end, bank)) if bank else calendar
    periods = _full_month_count(start, end, bank) if bank else len(calendar)

    def of(category: str) -> list[Txn]:
        return [txn for txn in txns if txn.category == category]

    def cash(rows: list[Txn]) -> Json:
        used = len({month_of(row.booking_date) for row in rows} & whole)
        return {**_totals(rows, months), "regularity": ratio(used, periods)}

    risk: Json = {}
    instalments = [txn for txn in of(LOAN_INSTALMENT) if txn.amount < 0 or not bank]
    cards = [txn for txn in of(CARD_SETTLEMENT) if txn.amount < 0] if bank else []
    if instalments or cards:
        repaid = -sum(txn.amount for txn in [*instalments, *cards])
        debts: Json = {}
        if instalments:
            debts["loanInstalment"] = _totals(instalments, months)
        if cards:
            debts["creditCard"] = _totals(cards, months)
        risk["indebtedness"] = {
            **debts,
            "total": _totals([*instalments, *cards], months),
            "incomeRatio": ratio(repaid, income),
        }
    deposits, withdrawals = of(CASH_DEPOSIT), of(CASH_WITHDRAWAL)
    if deposits:
        put_in = sum(txn.amount for txn in deposits)
        risk["cash"] = {"deposit": {**cash(deposits), "incomeRatio": ratio(put_in, income)}}
    if withdrawals:
        taken = sum(txn.amount for txn in withdrawals)
        risk.setdefault("cash", {})["withdrawal"] = {
            **cash(withdrawals),
            "expensesRatio": ratio(taken, expenses),
            "incomeRatio": ratio(-taken, income),
        }
    if reversals := of(REVERSAL):
        risk["unsuccessfulDirectDebit"] = {"chargeBack": _totals(reversals, months)}
    return risk


# --- cash flow ---


def _by_category(txns: Iterable[Txn]) -> dict[str, list[Txn]]:
    groups: dict[str, list[Txn]] = defaultdict(list)
    for txn in txns:
        groups[txn.category].append(txn)
    return dict(sorted(groups.items()))


def _month(month: str, txns: list[Txn], balances: dict[date, int], start: date, end: date) -> Json:
    first, last = month_bounds(month)
    rows = [txn for txn in txns if month_of(txn.booking_date) == month]
    flow = [txn for txn in rows if counts_as_flow(txn)]
    income = [txn for txn in flow if txn.amount > 0]
    expenses = [txn for txn in flow if txn.amount < 0]
    came_in, went_out = sum(t.amount for t in income), sum(t.amount for t in expenses)
    days = {day: value for day, value in balances.items() if first <= day <= last}
    before = balances.get(first - timedelta(days=1))
    values = list(days.values())
    balance = {
        "closingBalanceAmount": rupees(values[-1]),
        "averageBalanceAmount": rupees(mean(values)),
        "medianBalanceAmount": rupees(median(values)),
        "minimumBalanceAmount": rupees(min(values)),
        "maximumBalanceAmount": rupees(max(values)),
    }
    if before is not None:
        balance = {"openingBalanceAmount": rupees(before), **balance}

    def categories(group: list[Txn]) -> list[Json]:
        return [
            {"code": code, "amount": rupees(sum(t.amount for t in items)), "count": len(items)}
            for code, items in _by_category(group).items()
        ]

    internal = [txn.amount for txn in rows if txn.internal]
    return {
        "month": month,
        "fullMonth": start <= first and last <= end,
        "incomeAmount": rupees(came_in),
        "incomeByCategory": categories(income),
        "expensesAmount": rupees(went_out),
        "expensesByCategory": categories(expenses),
        "savingAmount": rupees(came_in + went_out),
        "savingRatio": ratio(came_in + went_out, came_in),
        "incomeExpensesRatio": ratio(came_in, -went_out),
        "overdraft": {"balanceBelowZeroDays": sum(value < 0 for value in values)},
        "balance": balance,
        "selfTransfers": {
            "income": rupees(sum(a for a in internal if a > 0)),
            "expenses": rupees(sum(a for a in internal if a < 0)),
        },
    }


def _stability(values: Sequence[float]) -> float:
    """1 minus the Gini coefficient of the monthly totals; 0 when there is only one month."""
    if len(values) < 2 or not sum(values):
        return 0.0
    differences = sum(abs(a - b) for a in values for b in values)
    return round(1 - differences / (2 * len(values) * abs(sum(values))), 2)


def _per_month(txns: list[Txn]) -> dict[str, int]:
    totals: dict[str, int] = defaultdict(int)
    for txn in txns:
        totals[month_of(txn.booking_date)] += txn.amount
    return dict(totals)


def _amount_stats(values: list[int], divisor: int) -> Json:
    return {
        "total": rupees(sum(values)),
        "average": rupees(sum(values) / divisor),
        "median": rupees(median(values)),
        "minimum": rupees(min(values)),
        "maximum": rupees(max(values)),
        "consistency": rupees(stdev(values)) if len(values) > 1 else 0.0,  # standard deviation
    }


def _period_category(
    code: str, txns: list[Txn], full: list[str], periods: int, divisor: int
) -> Json:
    """Medians and stability look only at months in which the category occurs."""
    amounts = _per_month(txns)
    counts = Counter(month_of(txn.booking_date) for txn in txns)
    in_full = [amounts[month] for month in full if month in amounts]
    result: Json = {
        "code": code,
        "amount": {
            "total": rupees(sum(amounts.values())),
            "average": rupees(sum(amounts.values()) / divisor),
            "median": rupees(median(amounts.values())),
            "stability": _stability(in_full),
        },
        "count": {
            "total": len(txns),
            "average": round(len(txns) / divisor, 2),
            "median": median(counts.values()),
            "regularity": ratio(len(in_full), periods),
        },
    }
    if len(txns) >= 3:
        average = mean(txn.amount for txn in txns)
        furthest = max(txns, key=lambda txn: abs(txn.amount - average))
        deviation = round(furthest.amount / average - 1, 2)
        if deviation:
            result["outlier"] = {"transactionId": furthest.txn_id, "deviation": deviation}
    return result


def _period(txns: list[Txn], start: date, end: date, bank: bool) -> Json:
    months, full = months_between(start, end), _whole_months(start, end, bank)
    periods = _full_month_count(start, end, bank)
    divisor = _month_count(start, end, bank)
    income = [t for t in txns if t.amount > 0 and counts_as_flow(t)]
    expenses = [t for t in txns if t.amount < 0 and counts_as_flow(t)]
    by_income, by_expense = _per_month(income), _per_month(expenses)
    came_in = [by_income.get(month, 0) for month in months]
    went_out = [by_expense.get(month, 0) for month in months]
    saving = [a + b for a, b in zip(came_in, went_out, strict=True)]

    def categories(group: list[Txn]) -> list[Json]:
        return [
            _period_category(c, r, full, periods, divisor) for c, r in _by_category(group).items()
        ]

    return {
        "incomeAmount": _amount_stats(came_in, divisor),
        "incomeByCategory": categories(income),
        "expensesAmount": _amount_stats(went_out, divisor),
        "expensesByCategory": categories(expenses),
        "savingAmount": {
            "total": rupees(sum(saving)),
            "average": rupees(sum(saving) / divisor),
            "median": rupees(median(saving)),
        },
        "savingRatio": ratio(sum(saving), sum(came_in)),
        "incomeExpensesRatio": ratio(sum(came_in), -sum(went_out)),
        "monthsWithNegativeSavingCount": sum(value < 0 for value in saving),
    }


# --- insights ---


def _recurring(txns: list[Txn], bank: bool) -> Json:
    """Counterparties (or equal wording or amounts) seen in 3+ months, about monthly or oftener."""
    groups: dict[tuple[str, str], list[Txn]] = defaultdict(list)
    for txn in txns:
        if bank:
            key = " ".join(_plain(txn).split()[:SAME_WORDS]) or str(txn.amount)
        else:
            key = txn.counterparty or _wording(txn) or str(txn.amount)
        groups[key, txn.category].append(txn)
    data = [
        _recurring_group(rows, bank)
        for rows in groups.values()
        if _is_recurring(sorted(row.booking_date for row in rows))
    ]
    data.sort(key=lambda item: -abs(item["monthlyAverageAmount"]))
    return {"data": data, "totalAmount": round(sum(i["monthlyAverageAmount"] for i in data), 2)}


def _is_recurring(days: list[date]) -> bool:
    if len({month_of(day) for day in days}) < 3:
        return False
    return (days[-1] - days[0]).days / (len(days) - 1) <= 35


def _wording(txn: Txn) -> str:
    """The description without its numbers, if at least two real words remain."""
    words = [w for w in re.sub(r"[^A-Z ]+", " ", txn.description.upper()).split() if len(w) > 2]
    return " ".join(words) if len(words) >= 2 else ""


def _plain(txn: Txn) -> str:
    """The description as CRIF shows it for a recurring group: letters only."""
    spaced = re.sub(r"[/*\-:_.,()|\\]", " ", txn.description.upper())
    return " ".join(re.sub(r"[^A-Z ]", "", spaced).split())


def _recurring_group(rows: list[Txn], bank: bool) -> Json:
    days = sorted(row.booking_date for row in rows)
    gaps = [(b - a).days for a, b in zip(days, days[1:], strict=False)]
    months = len({month_of(day) for day in days})
    result: Json = {
        "descriptionSource": (_plain(rows[0]) if bank else rows[0].counterparty)
        or _wording(rows[0])
        or rows[0].description,
        "monthlyAverageAmount": rupees(sum(row.amount for row in rows) / months),
        "matchedTransactions": [row.txn_id for row in rows],
        "matchedTransactionsCount": len(rows),
        "averageGapDays": round(mean(gaps)),
        "category": rows[0].category,
        "consistency": rupees(stdev(row.amount for row in rows)),
        "longevity": months,
        "fluctuationDays": max(gaps) - round(mean(gaps)),
    }
    if rows[0].counterparty:
        result["recurringOwner"] = {"name": rows[0].counterparty, "source": "description"}
    return result


def _next_month(month: str) -> str:
    return month_of(month_bounds(month)[1] + timedelta(days=1))


def _trend(values: list[float], steps: int) -> list[float]:
    """Continue a straight line fitted through the values. The next month, which is the
    unfinished current one, is skipped."""
    count = len(values)
    if count < 2:
        return [values[0] if values else 0.0] * steps
    middle, average = (count - 1) / 2, mean(values)
    slope = sum((i - middle) * (value - average) for i, value in enumerate(values)) / sum(
        (i - middle) ** 2 for i in range(count)
    )
    return [round(average + slope * (count + 1 + step - middle), 2) for step in range(steps)]


def _forecast(monthly: list[Json], whole: list[str], bank: bool) -> list[Json]:
    if bank and len(whole) < 2:
        return []
    basis = [month for month in monthly if month["month"] in whole] or monthly

    def without_loans(month: Json) -> float:
        loans = [c["amount"] for c in month["incomeByCategory"] if c["code"] == LOAN_DISBURSAL]
        return float(month["incomeAmount"] - sum(loans))

    income = _trend([without_loans(month) for month in basis], 3)
    expenses = _trend([month["expensesAmount"] for month in basis], 3)
    if bank:
        income, expenses = [max(v, 0.0) for v in income], [min(v, 0.0) for v in expenses]
    balance = _trend([month["balance"]["averageBalanceAmount"] for month in basis], 3)
    result, month = [], monthly[-1]["month"]
    for came_in, went_out, held in zip(income, expenses, balance, strict=True):
        month = _next_month(month)
        result.append(
            {
                "month": month,
                "incomeExpectedAmount": came_in,
                "expensesExpectedAmount": went_out,
                "savingExpectedAmount": round(came_in + went_out, 2),
                "balanceExpectedAmount": held,
            }
        )
    return result


def _insights(
    accounts: list[Account], txns: list[Txn], monthly: list[Json], start: date, end: date
) -> Json:
    flow = [txn for txn in txns if counts_as_flow(txn)]
    bank = _from_bank(accounts)
    divisor = _month_count(start, end, bank)
    income = round(sum(month["incomeAmount"] for month in monthly) / divisor, 2)
    expenses = round(sum(month["expensesAmount"] for month in monthly) / divisor, 2)
    saving = round(sum(month["savingAmount"] for month in monthly) / divisor, 2)
    closing = _combined_balance(accounts)["totalBalanceAmount"]
    current = monthly[-1]
    result: Json = {
        "recurringIncomes": _recurring([txn for txn in flow if txn.amount > 0], bank),
        "recurringExpenses": _recurring([txn for txn in flow if txn.amount < 0], bank),
        "bestAccountDirectDebit": _best_debit_day(accounts),
        "expensesRunwayMonths": round(max(closing, 0) / -expenses, 2) if expenses else 0.0,
    }
    if saving < 0:
        result["savingRunwayMonths"] = round(max(closing, 0) / -saving, 2)
    return {
        **result,
        "currentMonth": {
            "month": current["month"],
            "income": {"expectedAmount": income, "actualAmount": current["incomeAmount"]},
            "expenses": {"expectedAmount": expenses, "actualAmount": current["expensesAmount"]},
            "saving": {"expectedAmount": saving, "actualAmount": current["savingAmount"]},
        },
        "forecast": _forecast(monthly, _whole_months(start, end, bank), bank),
        # CRIF nearly always gives 0 for a bank's own statement
        "monthlyAffordableAmount": 0.0 if bank else max(saving, 0.0),
    }


def _best_debit_day(accounts: list[Account]) -> Json:
    """The account and day of the month with the highest average balance, over full months."""
    best: tuple[float, str, int] = (0.0, accounts[0].account_id, 1)
    for account in accounts:
        bank = not account.profile.aggregator
        full = set(_whole_months(account.start, account.end, bank))
        last_day = 31 if bank else 28
        by_day: dict[int, list[int]] = defaultdict(list)
        for day, balance in daily_balances([account], account.start, account.end).items():
            if day.day <= last_day and (month_of(day) in full or not (full or bank)):
                by_day[day.day].append(balance)
        for number, values in by_day.items():
            held = sum(values) / (len(full) or len(values)) if bank else mean(values)
            best = max(best, (held, account.account_id, number), key=lambda b: b[0])
    return {"accountId": best[1], "day": best[2], "amount": rupees(best[0])}
