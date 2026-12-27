"""Puts the sheets together into one Excel file."""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Font

from app.workbook import sheets
from app.workbook.cash_flow import is_emi, is_loan_credit
from app.workbook.fraud import Finding, soft_indicators
from app.workbook.rows import AccountData, Json, money
from app.workbook.style import Sheet


def build_workbook(accounts: list[AccountData], analytics: Json, score: Json) -> bytes:
    book = Workbook()
    if book.active is not None:
        book.remove(book.active)
    findings = [(account, soft_indicators(account)) for account in accounts]
    triggered = sum(finding.triggered for _, found in findings for finding in found)
    insights = analytics["cashFlow"]["insights"]

    def add(title: str) -> Sheet:
        return Sheet(book.create_sheet(title))

    sheets.customer_profile(add("Customer Profile"), accounts)
    sheets.score(add("Score"), score)
    sheets.summary(add("Summary"), analytics, accounts, triggered)
    sheets.cash_flow_analysis(add("Cash Flow Analysis"), accounts)
    sheets.funds(add("Fund Received"), accounts, "Credits", 1)
    sheets.funds(add("Fund Remittance"), accounts, "Debits", -1)
    sheets.daily_balances(add("Daily Balances"), accounts)
    if analytics["risk"]:
        sheets.risk(add("Risk"), analytics)
    listed = sheets.transactions_of
    listed(
        add("Cheque Bounce"),
        accounts,
        "Cheque Bounce Transactions",
        lambda row: row.code.startswith("CB_"),
    )
    listed(add("EMI"), accounts, "EMI Transactions", is_emi, "Lender Name")
    bounces = add("EMI Bounce")
    end = listed(bounces, accounts, "EMI Bounce Transactions", lambda row: row.code == "PB_01")
    sheets.probable_emi_bounces(bounces, accounts, end)
    listed(
        add("Payment Bounce"),
        accounts,
        "Payment Bounce Transactions",
        lambda row: row.code.startswith("PB_"),
    )
    sheets.bounce_charges(add("Payment Bounce Charges"), accounts)
    fraud_indicators(add("Fraud Indicators"), findings)
    if any(f.rows or f.days or f.months for _, found in findings for f in found):
        fraud_transactions(add("Fraud Transaction"), findings)
    sheets.forecast(add("Forecast"), analytics)
    money_in = [row for account in accounts for row in account.rows if row.amount > 0]
    money_out = [row for account in accounts for row in account.rows if row.amount < 0]
    sheets.by_category(add("Income by Category"), analytics, "incomeByCategory", money_in)
    listed(add("Salary"), accounts, "Salary Transactions", lambda row: row.code == "RE_05")
    listed(add("Loan Disbursal"), accounts, "Loan Disbursal Transactions", is_loan_credit)
    sheets.upi_credits(add("UPI Credits"), accounts)
    sheets.by_category(add("Expense by Category"), analytics, "expensesByCategory", money_out)
    for word, key in (("Income", "recurringIncomes"), ("Expenses", "recurringExpenses")):
        if insights[key]["data"]:
            sheets.recurring(add(f"Recurring {word}"), insights[key], word)
    listed(
        add("Excluded from Net Credit Debit"),
        accounts,
        "Excluded from Net Credit Debit Transactions",
        lambda row: row.excluded,
    )
    listed(
        add("Self Transfers"),
        accounts,
        "Self Transfer Transactions",
        lambda row: row.code == "FA_01",
    )
    if any(map(sheets.has_parties, accounts)):
        sheets.top_parties(add("Top 10 Buyer Supplier"), accounts)
    sheets.counterparties(add("Counterparty Analysis"), accounts)
    sheets.all_transactions(add("Transactions"), accounts)
    sheets.pdf_statements(add("PDF Statements"), accounts)
    file = BytesIO()
    book.save(file)
    return file.getvalue()


def fraud_indicators(sheet: Sheet, findings: list[tuple[AccountData, list[Finding]]]) -> None:
    sheet.title(1, "Metadata Fraud", 3)
    sheet.headings(2, ["PDF Name", "Fraud Type", "Identified"], "center")
    line = 3
    for account, _ in findings:
        for file in account.statements[:1]:  # CRIF lists only the first
            sheet.title(line, file["name"], 1)
            sheet.sheet.merge_cells(start_row=line, end_row=line + 1, start_column=1, end_column=1)
            for label, key in (("Suspicious Author", "suspiciousAuthor"), ("Date Modified", "")):
                sheet.sheet.cell(line, 2, label)
                sheet.wrap(line, 2)
                sheet.sheet.cell(line, 3, "TRUE" if file.get(key) else "FALSE")
                line += 1
    line += 2
    # One table for all accounts: "Triggered" and "Count" of each account side by side.
    sheet.title(line, "Soft Indicators", 2)
    heads = ["Fraud Type", "Description"]
    for place, (account, _) in enumerate(findings):
        sheet.title(line, account.number, 4 + 2 * place, first=3 + 2 * place)
        heads += ["Triggered", "Count"]
    sheet.headings(line + 1, heads, "center")
    line += 2
    for row, first in enumerate(findings[0][1] if findings else []):
        of_each = [found[row] for _, found in findings]
        blue = Font(name="Calibri", size=11, color="0000FF")
        for column, text in ((1, first.name), (2, first.description)):
            cell = sheet.sheet.cell(line, column, text)
            if of_each[0].triggered:
                cell.font = blue
        for place, finding in enumerate(of_each):
            for column, value in ((3, "Yes" if finding.triggered else "No"), (4, finding.count)):
                cell = sheet.sheet.cell(line, column + 2 * place, value)
                if finding.triggered:
                    cell.font = blue
        sheet.wrap(line, 2)
        line += 1
    sheet.fit(widths={2: 100.7})


def fraud_transactions(sheet: Sheet, findings: list[tuple[AccountData, list[Finding]]]) -> None:
    line = 1
    for account, found in findings:
        for finding in found:
            if not (finding.rows or finding.days or finding.months):
                continue
            sheet.title(line, finding.name, 4)
            sheet.title(line + 1, account.number, 4)
            if finding.days or finding.months:
                sheet.heading(line + 2, 1, "Dates" if finding.days else "Months", "center")
                line += 3
                for period in finding.months or [day.isoformat() for day in finding.days]:
                    sheet.put(line, 1, period)
                    line += 1
                line += 1
                continue
            heads = ["Transaction ID", "Transaction Date", "Narration", "Amount"]
            sheet.headings(line + 2, heads, "center")
            line += 3
            for row in finding.rows:
                values = (row.id, row.day.isoformat(), row.text, money(row.amount))
                for column, value in enumerate(values, 1):
                    sheet.put(line, column, value)
                line += 1
            line += 1
    sheet.fit()
