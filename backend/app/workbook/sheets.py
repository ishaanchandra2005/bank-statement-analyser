"""The sheets of the workbook, in Orchestrator's order and with its wording."""

from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import date
from statistics import mean
from typing import Any

from openpyxl.utils import get_column_letter

from app.pipeline.analytics import month_bounds, month_of
from app.workbook.cash_flow import (
    cash_flow,
    is_bounce_charge,
    is_emi,
    is_loan_credit,
    is_upi_in,
    trade_in,
    trade_out,
)
from app.workbook.emi_gaps import probable_bounces
from app.workbook.order import category_order
from app.workbook.rows import AccountData, Json, Row, category_names, money, month_label, total
from app.workbook.style import Sheet

BALANCE_DAYS = (5, 10, 15, 20, 25, 30)
TOP = 10
LONG = 87  # the widest column of descriptions

PROFILE = [
    ("Account ID", "", ""),
    ("Name of Account Holder", "name", "Customer name not found"),
    ("Address", "address", "Customer address not found"),
    ("Date of Birth", "dob", "Customer date of birth not found"),
    ("Email Address ", "email", "Customer Email not found"),
    ("PAN Number", "pan", "Customer PAN not found"),
    ("Mobile Number", "mobile", "Customer mobile number not found"),
    ("Name of Bank", "", ""),
    ("IFSC Code", "ifsc", "Bank IFSC code not found"),
    ("Account Type", "accountType", "Account type not found"),
    ("Account Opening date", "accountOpeningDate", "Account opening date not found"),
]
MONTH_HEADINGS = [
    "Month Year",
    "Full Month",
    "No. of Net Credits",
    "Net Monthly Credit",
    "Self Transfer-Credits",
    "No. of Credits",
    "Gross Monthly Credits",
    "No. of Net Debits",
    "Net Monthly Debit",
    "Self Transfer-Debits",
    "No. of Debits",
    "Gross Monthly Debits",
    "No. of I/W Return",
    "I/W Return",
    "No. of O/W Return",
    "O/W Return",
    "Loan Disbursal",
]


def customer_profile(sheet: Sheet, accounts: list[AccountData]) -> None:
    sheet.title(1, "Customer Profile", 13)
    labels = [label for label, _, _ in PROFILE]
    sheet.headings(2, [*labels, "Transaction Start Date", "Transaction End Date"], "center")
    for line, account in enumerate(accounts, 3):
        values = [account.profile.get(key) or missing for _, key, missing in PROFILE]
        if account.profile.get("name"):
            values[1] = values[1].upper()
        values[0], values[7] = account.number, account.bank
        values += [account.start.isoformat(), account.end.isoformat()]
        for column, value in enumerate(values, 1):
            sheet.put(line, column, value)
            sheet.center(line, column)
        sheet.wrap(line, 3)
    top = len(accounts) + 7
    for account in accounts:
        top = _account_months(sheet, account, top) + 5
    sheet.fit(widths={3: 45.7}, widest=45)


def _account_months(sheet: Sheet, account: AccountData, top: int) -> int:
    sheet.title(top, account.title, 6)
    sheet.heading(top + 1, 2, "Amount")
    sheet.headings(top + 1, ["Count", "Amount"], first=5)

    table = [_month_line(account, month) for month in account.months]
    daily = [line[-1] for line in table]

    def daily_average(months: int) -> int:
        return int(mean(daily[-months:])) if len(daily) >= months else 0

    def fixed_average(months: int) -> int:
        """Over the 5th, 10th and so on, leaving out days outside the statement."""
        first = account.months[-months:][0]
        held = [
            value
            for day, value in account.balances.items()
            if day.day in BALANCE_DAYS and month_of(day) >= first
        ]
        return int(sum(held) / len(held) / 100) if held and len(table) >= months else 0

    days = ",".join(map(str, BALANCE_DAYS))
    lines: list[tuple[str, float | str]] = [
        *((f"Average Daily Balance(Last {n} Month)", daily_average(n)) for n in (3, 6, 12)),
        ("Average Bank Balance 12 Months Custom", "NA"),
        *((f"Average Bank Balance({days}) {n}M", fixed_average(n)) for n in (3, 6, 12)),
    ]
    for line, (label, value) in enumerate(lines, top + 2):
        sheet.heading(line, 1, label)
        sheet.put(line, 2, value)
    for line, (label, start) in enumerate((("I/W Return", 12), ("O/W Return", 14)), top + 2):
        sheet.heading(line, 4, label)
        for column in (0, 1):
            value = round(sum(float(row[start + column]) for row in table), 2)
            sheet.put(line, 5 + column, value)

    line = top + 9
    balances = [f"Balance on {day}th" for day in BALANCE_DAYS]
    averages = [f"Average Bank Balance({days})", "Average Daily Balance (Monthly)"]
    sheet.headings(line, [*MONTH_HEADINGS, *balances, *averages])
    for month_line in table:
        line += 1
        for column, value in enumerate(month_line, 1):
            sheet.put(line, column, value)
        sheet.center(line, 2)
    line += 1
    sheet.total(line, 1, "Grand Total")
    for column in range(2, len(MONTH_HEADINGS)):
        value = round(sum(float(row[column]) for row in table), 2)
        sheet.total(line, column + 1, value)
    return line


def _fixed_day_balances(account: AccountData, month: str) -> list[int]:
    first, last = month_bounds(month)
    result = []
    for number in BALANCE_DAYS:
        day = date(first.year, first.month, number) if number <= last.day else None
        held = account.balances.get(day) if day else None
        result.append(int((held or 0) / 100))
    return result


def _month_line(account: AccountData, month: str) -> list[Any]:
    rows = account.by_month[month]
    credits = [row for row in rows if row.amount > 0]
    debits = [row for row in rows if row.amount < 0]
    net_in = [row for row in credits if not row.excluded]
    net_out = [row for row in debits if row.is_net_debit]
    own = [row for row in rows if row.code == "FA_01"]
    inward = [row for row in credits if row.code in ("CB_01", "CB_03", "PB_00", "PB_01", "PB_02")]
    outward = [row for row in credits if row.code in ("CB_02", "CB_04", "PB_03")]
    fixed = _fixed_day_balances(account, month)
    return [
        month_label(month),
        month in account.full_months,
        *(len(net_in), money(total(net_in))),
        money(total(row for row in own if row.amount > 0)),
        *(len(credits), money(total(credits)), len(net_out), money(total(net_out))),
        money(total(row for row in own if row.amount < 0)),
        *(len(debits), money(total(debits))),
        *(len(inward), money(total(inward)), len(outward), money(total(outward))),
        money(total(row for row in rows if is_loan_credit(row))),
        *fixed,
        sum(fixed) / len(fixed),
        money(mean(account.month_balances(month))),
    ]


def score(sheet: Sheet, value: Json) -> None:
    sheet.title(1, "Transaction Score Details", 2)
    lines = (("Score", "score"), ("Risk Area", "area"), ("Risk Tranche", "tranche"))
    for line, (label, key) in enumerate(lines, 2):
        sheet.heading(line, 1, label)
        sheet.sheet.cell(line, 2, value[key])
    if value.get("estimated"):
        sheet.sheet.cell(6, 1, "Estimated by Astra Analyzer. This is not CRIF's own score.")
    sheet.fit(widths={1: 23})


def _is_bounce(row: Row) -> bool:
    return is_bounce_charge(row) or (row.amount > 0 and row.code.startswith("PB_"))


def summary(sheet: Sheet, analytics: Json, accounts: list[AccountData], frauds: int) -> None:
    line = 1

    def section(title: str, heads: tuple[str | None, str] | None = None) -> None:
        nonlocal line
        sheet.title(line, title, 2)
        if heads:
            sheet.headings(line + 1, heads, "center")
        line += 2

    def write(label: str, value: object) -> None:
        nonlocal line
        sheet.put(line, 1, label)
        sheet.put(line, 2, value)
        sheet.right(line, 2)
        line += 1

    for account in accounts:
        section("Account Scorecard", (None, account.bank))
        kpi, period = account.details["kpi"], account.details["dataPeriod"]
        write("Account Id", account.account_id)
        write("Without Transactions", False)
        write("Start Date", period["startDate"])
        write("End Date", period["endDate"])
        write("Days Count", period["daysCount"])
        write("Full Month Count", period["fullMonthCount"])
        write("Significance Index", kpi["significanceIndex"])
        write("Newest Transaction Days", kpi["newestTransactionDays"])
        write("Oldest Transaction Days", kpi["oldestTransactionDays"])
        overdraft = kpi["overdraft"]
        known = "balanceBelowZeroDays" in overdraft
        before = "Overdraft " if known else ""
        for label, key in (
            ("Balance Below Zero Days", "balanceBelowZeroDays"),
            ("Average Balance Below Zero Amount", "averageBalanceBelowZeroAmount"),
            ("Longest Interval Below Zero Days", "longestIntervalBelowZeroDays"),
            ("Flag Credit Limit", "flagCreditLimit"),
            ("Days Below Zero Over Period Ratio", "daysBelowZeroOverPeriodRatio"),
        ):
            write(before + label, overdraft.get(key, "-"))
        line += 1

    flow = analytics["cashFlow"]
    period, insights = flow["periodAnalysis"], flow["insights"]
    section("Period Analysis", ("Item", "Details"))
    for word, key in (("Credit", "incomeAmount"), ("Debit", "expensesAmount")):
        for label, part in (
            ("Total", "total"),
            ("Average", "average"),
            ("Median", "median"),
            ("Minimum", "minimum"),
            ("Maximum", "maximum"),
            ("Consistency", "consistency"),
        ):
            write(f"{label} {word} Amount", period[key][part])
    write("Total Saving Amount", period["savingAmount"]["total"])
    write("Average Saving Amount", period["savingAmount"]["average"])
    write("Median Saving Amount", period["savingAmount"]["median"])
    write("Median Saving Ratio", period["savingRatio"])
    write("Median Credit to Debit Ratio", period["incomeExpensesRatio"])
    write("Median of Months With Negative Saving Count", period["monthsWithNegativeSavingCount"])
    write("Expenses Runway (Months)", insights["expensesRunwayMonths"])
    if period["savingAmount"]["average"] > 0:
        write("Monthly Affordable Amount", insights["monthlyAffordableAmount"])
    line += 1

    best = insights.get("bestAccountDirectDebit")
    if best and best["amount"]:
        section("Best Account to Debit from", ("Item", "Details"))
        chosen = next(
            (a.account_id for a in accounts if a.details["accountId"] == best["accountId"]),
            best["accountId"],
        )
        write("Account Id", chosen)
        write("Day", best["day"])
        write("Amount", best["amount"])
        line += 1
    else:
        line += 2
    section("Risk & Transaction Flags", None)
    line -= 1
    for account in accounts:
        sheet.headings(line, (None, account.bank), "center")
        line += 1
        write("Fraud Indicator (Count)", frauds)
        write("Bounce Narrations", sum(map(_is_bounce, account.rows)))
    sheet.fit()


def cash_flow_analysis(sheet: Sheet, accounts: list[AccountData]) -> None:
    line = 1
    for account in accounts:
        months = len(account.months)
        sheet.title(line, account.title, months + 2)
        labels = [month_label(month) for month in account.months]
        sheet.headings(line + 1, [*labels, "Total"], "center", first=2)
        line += 2
        for label, values, combine in cash_flow(account):
            sheet.heading(line, 1, label)
            for column, value in enumerate(values, 2):
                sheet.put(line, column, value)
            cells = f"B{line}:{get_column_letter(months + 1)}{line}"
            formula = {
                "sum": f"=SUM({cells})",
                "min": f"=MIN({cells})",
                "max": f"=MAX({cells})",
                "average": f"=IFERROR(AVERAGE({cells}),0)",
                "median": f"=IFERROR(MEDIAN({cells}),0)",
            }[combine]
            sheet.formula(line, months + 2, formula)
            line += 1
        line += 2
    sheet.fit(widths={column: 14.7 for column in range(2, 100)})


def funds(sheet: Sheet, accounts: list[AccountData], word: str, sign: int) -> None:
    """The ten largest credits or debits of each month."""
    line = 1
    for account in accounts:
        sheet.title(line, account.title, 3)
        heads = ["Date", f"Description(Top Ten {word}/Month)", "Amount"]
        sheet.headings(line + 2, heads, "center")
        line += 4
        for month in account.months:
            rows = [row for row in account.by_month[month] if row.amount * sign > 0]
            largest = sorted(rows, key=lambda row: -abs(row.amount))[:TOP]
            sheet.headings(line, [month_label(month), ""], "center")
            sheet.heading(line, 3, money(total(largest)))
            for row in largest:
                line += 1
                sheet.put(line, 1, row.day.isoformat())
                sheet.put(line, 2, row.text.lower())
                sheet.put(line, 3, money(row.amount))
            line += 1
        line += 2
    sheet.fit(widths={1: 15.7}, widest=LONG)


def daily_balances(sheet: Sheet, accounts: list[AccountData]) -> None:
    line = 1
    for account in accounts:
        sheet.title(line, account.title, len(account.months) + 1)
        for column, month in enumerate(account.months, 2):
            sheet.heading(line + 1, column, month_label(month), "center")
        for number in range(1, 32):
            sheet.heading(line + 1 + number, 1, f"Day {number}")
        for day, held in account.balances.items():
            column = account.months.index(day.strftime("%Y-%m")) + 2
            sheet.put(line + 1 + day.day, column, money(held))
        line += 35
    sheet.fit(widths={1: 14.7})


def upi_credits(sheet: Sheet, accounts: list[AccountData]) -> None:
    line = 1
    for account in accounts:
        sheet.title(line, account.title, 2 * len(account.months) + 1)
        for number in range(1, 32):
            sheet.heading(line + 1 + number, 1, f"Day {number}")
        for index, month in enumerate(account.months):
            sheet.title(line + 1, month_label(month), 2 * index + 3, first=2 * index + 2)
            days: dict[int, list[Row]] = defaultdict(list)
            for row in account.by_month[month]:
                if is_upi_in(row):
                    days[row.day.day].append(row)
            for number, rows in days.items():
                sheet.put(line + 1 + number, 2 * index + 2, len(rows))
                sheet.put(line + 1 + number, 2 * index + 3, money(total(rows)))
        line += 35
    sheet.fit(widths={1: 15.7})


RISK_HEADINGS = [
    "Total Transactions Amount",
    "Total Transactions Count",
    "Monthly Average Transactions Amount",
    "Monthly Average Transactions Count",
]
TOTALS = [
    "periodTotalTransactionsAmount",
    "periodTotalTransactionsCount",
    "monthlyAverageTransactionsAmount",
    "monthlyAverageTransactionsCount",
]


def risk(sheet: Sheet, analytics: Json) -> None:
    parts = analytics["risk"]
    debts, cash = parts.get("indebtedness", {}), parts.get("cash", {})
    gambling, games = parts.get("gambling", {}), parts.get("onlineGames", {})
    _debts(sheet, debts)
    if cash and debts:  # CRIF leaves these out for a customer without debts
        _cash_and_games(sheet, cash, gambling, games)
        _ratios(sheet, debts, cash, gambling, games)
    elif debts:
        sheet.title(12, "Cash Transactions", 6)
        sheet.headings(13, [*RISK_HEADINGS, "Regularity"], "center", first=2)
    sheet.fit()


def _debts(sheet: Sheet, debts: Json) -> None:
    sheet.title(1, "Indebtedness", 5)
    sheet.headings(2, RISK_HEADINGS, "center", first=2)
    if not debts:
        return
    for line, (label, key) in enumerate(
        (
            ("Loan Installment", "loanInstalment"),
            ("Mortgage Installment", "mortgageInstalment"),
            ("Card Installment", "creditCard"),
            ("Leasing", "leasing"),
            ("Interest", "interest"),
            ("Debt Collection", "debtCollection"),
        ),
        3,
    ):
        sheet.heading(line, 1, label)
        for column, part in enumerate(TOTALS, 2):
            sheet.put(line, column, debts.get(key, {}).get(part, 0))
    sheet.total(9, 1, "Total", "left")
    for column, part in enumerate(TOTALS, 2):
        sheet.total(9, column, debts.get("total", {}).get(part, 0))


def _cash_and_games(sheet: Sheet, cash: Json, gambling: Json, games: Json) -> None:
    for top, title, lines in (
        (
            12,
            "Cash Transactions",
            (
                ("Cash Withdrawal", cash.get("withdrawal", {})),
                ("Cash Deposit", cash.get("deposit", {})),
            ),
        ),
        (17, "Gambling and Online Games", (("Gambling", gambling), ("Online Games", games))),
    ):
        sheet.title(top, title, 6)
        sheet.headings(top + 1, [*RISK_HEADINGS, "Regularity"], "center", first=2)
        for line, (label, values) in enumerate(lines, top + 2):
            sheet.heading(line, 1, label)
            for column, part in enumerate([*TOTALS, "regularity"], 2):
                sheet.put(line, column, values.get(part, 0))


def _ratios(sheet: Sheet, debts: Json, cash: Json, gambling: Json, games: Json) -> None:
    sheet.title(22, "Key Ratios", 2)
    withdrawal = cash.get("withdrawal", {})
    for line, (label, value) in enumerate(
        (
            ("Indebtedness to Income Ratio", debts.get("incomeRatio", "NA")),
            ("Cash Withdrwal to Total Credit Ratio", withdrawal.get("incomeRatio", "NA")),
            ("Cash Withdrwal to Total Debit Ratio", withdrawal.get("expensesRatio", "NA")),
            ("Gambling Expenses to Total Debit Ratio", gambling.get("expensesRatio", "NA")),
            ("Gambling Income to Total Credit Ratio", gambling.get("incomeRatio", "NA")),
            ("Online Gaming Expenses to Total Debit Ratio", games.get("expensesRatio", "NA")),
            ("Online Gaming Income to Total Credit Ratio", games.get("incomeRatio", "NA")),
        ),
        23,
    ):
        sheet.heading(line, 1, label)
        sheet.put(line, 2, value)


def transactions_of(
    sheet: Sheet,
    accounts: list[AccountData],
    title: str,
    wanted: Callable[[Row], bool],
    last: str = "Counter Party",
) -> int:
    """Returns the line after the last one used."""
    sheet.title(1, title, 6)
    line = 2
    for account in accounts:
        sheet.title(line, account.title, 6)
        heads = ["Transaction Id", "Date", "Description", "Amount", "Category", last]
        sheet.headings(line + 1, heads)
        line += 2
        for row in account.rows:
            if wanted(row):
                values = (row.id, row.day, row.text, money(row.amount), row.category, row.party)
                for column, value in enumerate(values, 1):
                    sheet.put(line, column, value)
                line += 1
        line += 2
    sheet.fit(widths={1: 20.7, 4: 15.7}, widest=LONG)
    return line


def probable_emi_bounces(sheet: Sheet, accounts: list[AccountData], line: int) -> None:
    found = [(account, probable_bounces(account, is_emi)) for account in accounts]
    if not any(gaps for _, gaps in found):
        return
    sheet.title(line, "Probable Bounce EMI Transactions", 6)
    line += 1
    for account, gaps in found:
        if not gaps:
            continue
        sheet.title(line, account.title, 6)
        heads = ["EMI Group ID", "Clean Narration", "Missing EMI Month", "Bounce Charge Present"]
        sheet.headings(line + 1, heads)
        line += 2
        for gap in gaps:
            values = (gap.group, gap.narration, gap.month, "Yes" if gap.charged else "No")
            for column, value in enumerate(values, 1):
                sheet.put(line, column, value)
            line += 1
        line += 2
    sheet.fit(widths={1: 20.7, 4: 15.7}, widest=LONG)


def bounce_charges(sheet: Sheet, accounts: list[AccountData]) -> None:
    sheet.title(1, "Payment Bounce Charges for different Bank Accounts", 4)
    line = 3
    for account in accounts:
        months: dict[str, list[Row]] = defaultdict(list)
        for row in account.rows:
            if is_bounce_charge(row):
                months[row.month].append(row)
        if not months:
            continue
        sheet.title(line, f"{account.account_id}_{account.bank}", 4)
        sheet.headings(line + 1, ["Transaction ID", "Date", "Narration", "Amount"])
        line += 2
        for month, rows in sorted(months.items()):
            sheet.title(line, month, 4)
            line += 1
            for row in rows:
                for column, value in enumerate(
                    (row.id, row.day, row.text.lower(), money(row.amount)), 1
                ):
                    sheet.put(line, column, value)
                line += 1
        line += 1
    sheet.fit(widest=LONG)


def forecast(sheet: Sheet, analytics: Json) -> None:
    insights = analytics["cashFlow"]["insights"]
    now = insights["currentMonth"]
    sheet.title(1, "Current Month", 2)
    sheet.headings(2, ["Items", "Values"])
    sheet.sheet.cell(3, 1, "Month")
    sheet.put(3, 2, now["month"])
    line = 4
    for label, key in (("Income", "income"), ("Expenses", "expenses"), ("Saving", "saving")):
        for word, part in (("Expected", "expectedAmount"), ("Actual", "actualAmount")):
            sheet.sheet.cell(line, 1, f"{label} {word} Amount")
            sheet.put(line, 2, now[key][part])
            line += 1
    coming = insights["forecast"]
    if coming:
        sheet.title(11, "Forecast", len(coming) + 1)
        sheet.headings(12, ["Items", *("Value" for _ in coming)])
        for line, (label, key) in enumerate(
            (
                ("Month", "month"),
                ("Income Expected Amount", "incomeExpectedAmount"),
                ("Expenses Expected Amount", "expensesExpectedAmount"),
                ("Saving Expected Amount", "savingExpectedAmount"),
                ("Balance Expected Amount", "balanceExpectedAmount"),
            ),
            13,
        ):
            sheet.sheet.cell(line, 1, label)
            for column, month in enumerate(coming, 2):
                sheet.put(line, column, month[key])
    sheet.fit()


def by_category(sheet: Sheet, analytics: Json, key: str, rows: list[Row]) -> None:
    flow, names = analytics["cashFlow"], category_names()
    by_code = {group["code"]: group for group in flow["periodAnalysis"][key]}
    period_order, monthly_order = category_order([row for row in rows if row.code in by_code])
    groups = [by_code[code] for code in period_order]
    sheet.title(1, "Categorywise Details - Period", 11)
    sheet.headings(
        2,
        [
            "Category",
            *(f"{word} Amount" for word in ("Total", "Average", "Median", "Stability")),
            *(f"{word} Count" for word in ("Total", "Average", "Median", "Regularity")),
            "Transactionid Outlier",
            "Deviation Outlier",
        ],
    )
    line = 3
    for group in groups:
        outlier = group.get("outlier", {})
        amounts = (group["amount"][k] for k in ("total", "average", "median", "stability"))
        counts = (group["count"][k] for k in ("total", "average", "median", "regularity"))
        values = [names.get(group["code"], group["code"]), *amounts, *counts]
        values += [outlier.get("transactionId"), outlier.get("deviation")]
        for column, value in enumerate(values, 1):
            sheet.put(line, column, value)
        line += 1
    months = flow["monthlyAnalysis"]  # newest first
    line += 1
    style = "%B, %Y" if key == "incomeByCategory" else "%b-%Y"  # CRIF writes them differently
    names_of_months = [month_bounds(m["month"])[0].strftime(style) for m in months]
    sheet.title(line, "Categorywise Details - Monthly", len(months) + 1)
    sheet.headings(line + 1, ["Category", *names_of_months])
    line += 2
    for code in monthly_order:
        sheet.put(line, 1, names.get(code, code))
        for column, month in enumerate(months, 2):
            found = next((c for c in month[key] if c["code"] == code), None)
            if found:
                sheet.put(line, column, found["amount"])
        line += 1
    sheet.fit(widest=60)


def recurring(sheet: Sheet, groups: Json, word: str) -> None:
    sheet.heading(1, 1, f"Total Recurring {word} Amount")
    sheet.title(1, f"Total Recurring {word} Amount", 1)
    sheet.put(2, 1, groups["totalAmount"])
    sheet.headings(
        4,
        [
            "Narration",
            "Category",
            "Monthly Average Amount",
            "Matched Transaction Count",
            "Average number of days between recurrences",
        ],
        "center",
    )
    names = category_names()
    for line, group in enumerate(groups["data"], 5):
        sheet.put(line, 1, group["descriptionSource"])
        sheet.put(line, 2, names.get(group["category"], group["category"]))
        sheet.put(line, 3, group["monthlyAverageAmount"])
        for column, key in ((4, "matchedTransactionsCount"), (5, "averageGapDays")):
            sheet.sheet.cell(line, column, group[key])
    sheet.fit(widest=60)


Parties = list[tuple[str, float]]


def largest_parties(rows: Iterable[Row]) -> Parties:
    """The ten largest. As at CRIF, transactions without a name count as one of the ten."""
    totals: dict[str, int] = defaultdict(int)
    for row in rows:
        totals[row.party] += abs(row.amount)
    ranked = sorted(totals.items(), key=lambda item: -item[1])[:TOP]
    return [(party, money(amount)) for party, amount in ranked if party]


def _parties(account: AccountData, rows: Iterable[Row], rule: Callable[[Row], bool]) -> Parties:
    return [] if account.has_salary else largest_parties(filter(rule, rows))


def has_parties(account: AccountData) -> bool:
    return any(_parties(account, account.rows, rule) for rule in (trade_in, trade_out))


def top_parties(sheet: Sheet, accounts: list[AccountData]) -> None:
    sheet.title(1, "Top Buyer Supplier", 7)
    line = 2
    for account in accounts:
        sheet.title(line, account.title, 7)
        heads = ["S. No.", "Buyers", "Amount", None, "S. No.", "Suppliers", "Amount"]
        sheet.headings(line + 2, heads, "center")
        lists = [_parties(account, account.rows, rule) for rule in (trade_in, trade_out)]
        for first, parties in zip((1, 5), lists, strict=True):
            sheet.sheet.cell(line + 3, first, 1)
            for number, (party, amount) in enumerate(parties, 1):
                sheet.sheet.cell(line + 2 + number, first, number)
                sheet.put(line + 2 + number, first + 1, party)
                sheet.put(line + 2 + number, first + 2, amount)
        line += 15
    sheet.fit()


def counterparties(sheet: Sheet, accounts: list[AccountData]) -> None:
    line = 1
    for account in accounts:
        sheet.title(line, account.title, 7)
        line += 1
        for word, rule in (("Buyers", trade_in), ("Suppliers", trade_out)):
            for index, month in enumerate(account.months):
                first = 3 * index + 1
                sheet.title(line, month, first + 2, first=first)
                sheet.headings(line + 1, ["S. No.", word, "Amount"], "center", first=first)
                parties = _parties(account, account.by_month[month], rule)
                for number in range(1, TOP + 1):
                    sheet.number_with_line(line + 1 + number, first, number)
                    if number <= len(parties):
                        party, amount = parties[number - 1]
                        sheet.put(line + 1 + number, first + 1, party)
                        sheet.put(line + 1 + number, first + 2, amount)
                if not parties:
                    sheet.put(line + 2, first + 2, 0)
            line += 13
        line += 2
    sheet.fit()


def all_transactions(sheet: Sheet, accounts: list[AccountData]) -> None:
    heads = ["Account ID", "Transaction ID", "Date", "Narration", "Category", "Credit", "Debit"]
    sheet.headings(1, [*heads, "Balance", "Payment Mode", "Counter Party"])
    line = 2
    for account in accounts:
        for row in account.rows:
            amount = money(abs(row.amount))
            values = [account.number, row.id, row.day, row.text, row.category]
            values += [amount, None] if row.amount > 0 else [None, amount]
            held = None if row.balance is None else money(row.balance)
            for column, value in enumerate([*values, held, row.mode, row.party or None], 1):
                sheet.put(line, column, value)
            sheet.center(line, 9)
            line += 1
    sheet.fit(widest=60)


def pdf_statements(sheet: Sheet, accounts: list[AccountData]) -> None:
    for column, text in enumerate(
        ("PDF Name", "Status", "Pages Count", "File Type", "Account ID"), 1
    ):
        sheet.title(1, text, column, first=column)
    line = 2
    for account in accounts:
        for file in account.statements:
            values = (file["name"], 1, file["pages"], "EPDF", account.number)
            sheet.put(line, 1, file["name"])
            for column, value in enumerate(values[1:], 2):
                sheet.sheet.cell(line, column, value)
            line += 1
    sheet.fit(widest=60)
