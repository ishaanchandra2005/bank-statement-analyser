"""The monthly measures of the "Cash Flow Analysis" sheet.

CRIF does not document them. Each rule was found by matching the monthly figures in its files
with the transactions in the same files.
"""

import re
from collections.abc import Callable
from statistics import mean, median

from app.workbook.rows import AccountData, Row, money, total

Rule = Callable[[Row], bool]

TRADE_IN = {"OO_13", "RE_00", "RE_01", "RE_11", "RE_12", "RE_13", "RE_15", "RE_17"}
TRADE_OUT = {"HO_04", "OO_01", "OO_02", "OO_07", "OO_08", "OO_11", "OO_13"}
INCOME = {"ZZ_98", "RE_12", "RE_10", "RE_05", "RE_04", "FA_00"}
OTHER_INCOME = (INCOME - {"RE_05"}) | {"RE_03", "RE_06", "RE_07", "RE_08"}
EXPENSES = {"ET_00", "ET_02", "FA_00", "FA_04", "FA_05", "FD_00", "HE_00", "HE_02", "HF_00"}
EXPENSES |= {"HF_01", "HF_04", "HF_05", "HF_07", "HF_08", "HO_00", "HO_01", "HO_02", "IN_00"}
EXPENSES |= {"OO_00", "OO_08", "SH_03", "TR_00", "ZZ_99"}
SYSTEM = re.compile(
    r"\bn?ach\b|achdr|cmp mandate|si loan|\becs\b|\bret\b|return|rtnchg|dishono|maint"
    r"|clg rejection|chq courier|cheque issue ch"
)
BOUNCE_CHARGE = re.compile(
    r"(ach|nach|ecs|mandate?|mand dr).*(ret|rtn|return|chrg|charge|insuff)|(ret|rtn|return)\b.*nach"
)


def _is(sign: int, *codes: str) -> Rule:
    return lambda row: row.amount * sign > 0 and row.code in codes


def _group(sign: int, prefix: str) -> Rule:
    return lambda row: row.amount * sign > 0 and row.code.startswith(prefix)


def _says(sign: int, pattern: str, *codes: str) -> Rule:
    compiled = re.compile(pattern)

    def matches(row: Row) -> bool:
        right_way = not sign or row.amount * sign > 0
        return (
            right_way
            and (not codes or row.code in codes)
            and bool(compiled.search(row.text.lower()))
        )

    return matches


def is_bounce_charge(row: Row) -> bool:
    return row.code in ("TF_01", "OO_15") and bool(BOUNCE_CHARGE.search(row.text.lower()))


def _is_expense(row: Row) -> bool:
    return row.amount < 0 and row.code in EXPENSES


def _is_system(row: Row) -> bool:
    if row.amount >= 0:
        return False
    text = row.text.lower()
    return row.code in ("OO_04", "OO_14") or bool(SYSTEM.search(text))


def is_credit(row: Row) -> bool:
    return row.amount > 0


def is_debit(row: Row) -> bool:
    return row.amount < 0


def is_upi_in(row: Row) -> bool:
    return row.amount > 0 and row.mode == "UPI"


def is_upi_out(row: Row) -> bool:
    return row.amount < 0 and bool(re.search(r"\bupi", row.text.lower()))


is_cash_deposit = _is(1, "RE_15")
is_atm = _is(-1, "OO_01")
is_loan_credit = _is(1, "LO_05", "LO_01")
is_emi = _is(-1, "LO_03")
trade_in, trade_out = _is(1, *TRADE_IN), _is(-1, *TRADE_OUT)

# CRIF writes these without a sign
ABSOLUTE = {"Total of Payment Bounce Charges Amount", "Total of Reversal Amount"}

# Count label, amount label, which rows
PAIRS: list[tuple[str, str, Rule]] = [
    ("Total No. of Credit Transactions", "Total of Credit Transactions Amount", is_credit),
    ("Total No. of Debit Transactions", "Total of Debit Transactions Amount", is_debit),
    (
        "Total No. of Net/Business Credit Transactions",
        "Total of Net/Business Credit Transactions Amount",
        lambda row: row.amount > 0 and not row.excluded,
    ),
    (
        "Total No. of Net Debit Transactions",
        "Total of Net Debit Transactions Amount",
        lambda row: row.is_net_debit,
    ),
    (
        "Total No. of Cash Withdrawals",
        "Total of Cash Withdrawals Amount",
        _says(-1, r"cash withdrawal|cheque withdrawal"),
    ),
    ("Total No. of ATM Cash Withdrawals", "Total of ATM Cash Withdrawals Amount", is_atm),
    ("Total No. of Cash Deposits", "Total of Cash Deposits Amount", is_cash_deposit),
    (
        "Total No. of Cheque Return Charges",
        "Total of Cheque Return Charges Amount",
        lambda row: (
            abs(row.amount) < 100000
            and _says(-1, r"\b(chq|cheque|clg)\b.*(ch(ar|r)?ge?s?\b|chg|dishono)")(row)
        ),
    ),
    (
        "Total No. of Cheque Bounce Inward",
        "Total of Cheque Bounce Inward Amount",
        _is(1, "CB_01", "CB_03"),
    ),
    (
        "Total No. of Cheque Bounce Outward",
        "Total of Cheque Bounce Outward Amount",
        _is(1, "CB_02", "CB_04"),
    ),
    (
        "Total No. of Technical Cheque Bounce",
        "Total of Technical Cheque Bounce",
        lambda row: _is(1, "CB_01", "CB_02")(row) or _is(-1, "CB_00")(row),
    ),
    (
        "Total No. of Non Technical Cheque Bounce",
        "Total of Non Technical Cheque Bounce",
        _is(1, "CB_03", "CB_04"),
    ),
    (
        "Total No. of Inward Payment Bounce",
        "Total of Inward Payment Bounce Amount",
        _is(1, "PB_00", "PB_01", "PB_02"),
    ),
    (
        "Total No. of Payment Bounce Charges",
        "Total of Payment Bounce Charges Amount",
        is_bounce_charge,
    ),
]
MORE_PAIRS: list[tuple[str, str, Rule]] = [
    (
        "Total No. of Cheque Issue",
        "Total of Cheque Issue Amount",
        lambda row: (
            row.code not in ("TF_01", "TF_02", "TF_03")
            and not row.code.startswith("CB_")
            and _says(-1, r"\b(chq|cheque|clg)\b(?!\s*:\s*\d*\s*$)")(row)
        ),
    ),
    (
        "Total No. of Cheque Deposit",
        "Total of Cheque Deposit Amount",
        lambda row: (
            not row.code.startswith("CB_")
            and row.code != "II_03"
            and _says(1, r"\b(chq|cheque|clg)\b(?!\s*:\s*\d*\s*$)")(row)
        ),
    ),
    ("Total No. of EMI Bounce", "Total of EMI Bounce Amount", _is(1, "PB_01")),
    ("Total No. of EMI", "Total of EMI Amount", is_emi),
    (
        "Total No. of Credit Internal Transfer",
        "Total of Credit Internal Transfer Amount",
        _is(1, "FA_01"),
    ),
    (
        "Total No. of Debit Internal Transfer",
        "Total of Debit Internal Transfer Amount",
        _is(-1, "FA_01"),
    ),
    ("Total No. of Loan Disbursal", "Total of Loan Disbursal Amount", is_loan_credit),
    ("Total No. of Interest Received", "Total of Interest Received Amount", _is(1, "II_03")),
    ("Total No. of Interest Paid", "Total of Interest Paid Amount", _is(-1, "LO_07")),
]
LAST_PAIRS: list[tuple[str, str, Rule]] = [
    ("Total No. of Bank Charges", "Total of Bank Charges", _is(-1, "TF_01")),
    ("Total No. of Penal Charges", "Total of Penal Charges", _is(-1, "OO_14")),
    (
        "Total No. of Reversal Transactions",
        "Total of Reversal Amount",
        lambda row: row.code in ("RE_23", "OO_04"),
    ),
    (
        "Total No. of ECS/NACH Transaction",
        "Total of ECS/NACH Amount",
        lambda row: (
            _says(0, r"\b(ecs|nach)\b")(row) and not re.search(r"\bret\b", row.text.lower())
        ),
    ),
    ("Total No. of Expense Transaction", "Total of Expense Amount", _is_expense),
]
FINAL_PAIRS: list[tuple[str, str, Rule]] = [
    ("Total No. of Income Transaction", "Total of Income Amount", _is(1, *INCOME)),
    ("Total No. of Inward UPI Transactions", "Total of Inward UPI Amount", is_upi_in),
    ("Total No. of Outward UPI Transactions", "Total of Outward UPI Amount", is_upi_out),
    ("Total No. of Card Settlement", "Total of Card Settlement Amount", _is(-1, "LO_01")),
    ("Total No. of Investment", "Total of Investment Amount", _group(-1, "IO_")),
    ("Total No. of Investment Income", "Total of Investment Income Amount", _group(1, "II_")),
]
TRADE_PAIRS: list[tuple[str, str, Rule]] = [
    (
        "Total No. of Trade Credit Transactions",
        "Total of Trade Credit Transactions Amount",
        trade_in,
    ),
    (
        "Total No. of Trade Debit Transactions",
        "Total of Trade Debit Transactions Amount",
        trade_out,
    ),
    (
        "Total No. of Non Trade Credit Transactions",
        "Total of Non Trade Credit Transactions Amount",
        lambda row: row.amount > 0 and not trade_in(row),
    ),
    (
        "Total No. of Non Trade Debit Transactions",
        "Total of Non Trade Debit Transactions Amount",
        lambda row: row.amount < 0 and not trade_out(row),
    ),
]
SYSTEM_PAIRS: list[tuple[str, str, Rule]] = [
    (
        "Total No. of System Initiated Transaction",
        "Total of System Initiated Transaction Amount",
        _is_system,
    ),
]


def cash_flow(account: AccountData) -> list[tuple[str, list[float], str]]:
    """Each measure: its label, its value per month and how the Total column combines them."""
    months = [account.by_month[month] for month in account.months]
    result: list[tuple[str, list[float], str]] = []

    def add(label: str, values: list[float], combine: str = "sum") -> None:
        result.append((label, values, combine))

    def add_pairs(pairs: list[tuple[str, str, Rule]], months: list[list[Row]] = months) -> None:
        for count_label, amount_label, rule in pairs:
            chosen = [[row for row in rows if rule(row)] for rows in months]
            add(count_label, [len(rows) for rows in chosen])
            if amount_label in ABSOLUTE:
                add(amount_label, [money(sum(abs(r.amount) for r in rows)) for rows in chosen])
            elif amount_label == "Total of Investment Amount":
                add(amount_label, [round(total(rows) / 100) for rows in chosen])
            else:
                add(amount_label, [money(total(rows)) for rows in chosen])

    def count(label: str, rule: Rule) -> None:
        add(label, [sum(map(rule, rows)) for rows in months])

    def amount(label: str, rule: Rule) -> None:
        add(label, [money(total(row for row in rows if rule(row))) for rows in months])

    credits = [total(row for row in rows if row.amount > 0) for rows in months]
    debits = [total(row for row in rows if row.amount < 0) for rows in months]

    add_pairs(PAIRS)
    nothing = [0.0] * len(months)
    add("OD Interest Delayed Days", nothing)
    add("Average Utilization of OD/CC %", nothing)
    add_pairs(MORE_PAIRS)
    amount("Total of Salary Amount", _is(1, "RE_05"))
    amount(
        "Total of Other Income Amount",
        _is(1, *OTHER_INCOME),
    )
    minimum = _says(-1, r"insufficient bal|maint|min(imum)? bal")
    count("Total No. of Minimum Balance Charges", minimum)
    amount("Total Amount of Minimum Balance Charges", minimum)
    count(
        "Total No. of Cash Deposit Range(9-10)L",
        lambda row: is_cash_deposit(row) and 900000_00 <= row.amount <= 1000000_00,
    )
    count(
        "Total No. of Cash Deposit Range(40-50)K",
        lambda row: is_cash_deposit(row) and 40000_00 <= row.amount <= 50000_00,
    )
    add("Total No. of ATM Withdrawal Above 2000", nothing)
    deposits = [total(row for row in rows if is_cash_deposit(row)) for rows in months]
    add(
        "Percentage of Cash Deposits out of Total Credit",
        [round(100 * d / c, 2) if c else 0 for d, c in zip(deposits, credits, strict=True)],
        "average",
    )
    add_pairs(LAST_PAIRS)
    expenses = [[row.amount for row in rows if _is_expense(row)] for rows in months]
    add("Average Bank Expense", [money(mean(rows)) if rows else 0 for rows in expenses], "average")
    add_pairs(FINAL_PAIRS)
    settled = [[row for row in rows if is_upi_in(row) or is_upi_out(row)] for rows in months]
    add("Total No. of UPI Settlement", [len(rows) for rows in settled])
    add(
        "Total of UPI Settlement Amount",
        [money(sum(abs(r.amount) for r in rows)) for rows in settled],
    )
    add("Unique Days of UPI Settlement", [len({row.day for row in rows}) for rows in settled])
    add_pairs(TRADE_PAIRS, [[] for _ in months] if account.has_salary else months)
    add_pairs(SYSTEM_PAIRS)
    count(
        "Total No. of Customer Initiated Transaction", lambda r: r.amount < 0 and not _is_system(r)
    )

    held = [account.month_balances(month) for month in account.months]
    below = [[value for value in values if value < 0] for values in held]
    add("Minimum of EOD Balance", [int(min(values) / 100) for values in held], "min")
    add("Maximum of EOD Balance", [int(max(values) / 100) for values in held], "max")
    add("Total No. of Negative EOD Balances", [len(values) for values in below])
    add(
        "Monthly Avg(-ve eod)",
        [int(mean(values) / 100) if values else 0 for values in below],
        "average",
    )
    add("Average Daily Balance Monthly", [money(mean(values)) for values in held], "average")
    add("Average Bank Balance (Custom)", _without_loans(account), "average")
    count("Online Gambling/ Gaming Transactions", lambda row: row.code in ("HF_03", "HF_10"))
    count("Transaction Related to Liquor", _is(-1, "FD_04"))
    count("ACH (Automated Clearing House) Payment", _says(-1, r"ach[ /-]?d|\bach\b"))
    count(
        "SI (Standing Instruction)Payment",
        lambda row: row.mode != "UPI" and _says(-1, r"\bsi\b|standing instruction")(row),
    )
    saving = [a + b for a, b in zip(credits, debits, strict=True)]
    add("Saving Amount", [money(value) for value in saving])
    add(
        "Saving to Total Credit Ratio",
        [round(s / c, 2) if c else 0 for s, c in zip(saving, credits, strict=True)],
        "average",
    )
    add(
        "Credit to Debit Ratio",
        [round(c / -d, 2) if d else 0 for c, d in zip(credits, debits, strict=True)],
        "average",
    )
    add("Median Balance Amount", [money(median(values)) for values in held], "median")
    return result


def _without_loans(account: AccountData) -> list[float]:
    """The average daily balance if none of the loans received so far were in the account."""
    result: list[float] = []
    for month in account.months:
        held = []
        for day, balance in account.balances.items():
            if day.strftime("%Y-%m") == month:
                loans = total(r for r in account.rows if r.day <= day and r.code == "LO_05")
                held.append(balance - loans)
        result.append(int(mean(held) / 100))
    return result
