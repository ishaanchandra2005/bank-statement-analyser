"""Reading dates, money and column headings out of statement text."""

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

DATE_FORMATS = (
    "%d/%m/%Y %d/%m/%y %d-%m-%Y %d-%m-%y %d.%m.%Y %d.%m.%y %Y-%m-%d %Y/%m/%d %Y.%m.%d "
    "%d-%b-%Y %d-%b-%y %d/%b/%Y %d-%B-%Y"
).split() + ["%d %b %Y", "%d %b %y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y"]
DATE_PATTERN = (
    r"\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{4}[-/.]\d{2}[-/.]\d{2}"
    r"|\d{1,2}[-/ ][A-Za-z]{3,9}[-/ ]\d{2,4}|[A-Za-z]{3,9} \d{1,2},? \d{4}"
)
DATE_AT_START = re.compile(rf"\s*({DATE_PATTERN})(?!\d)")
MONEY_WORD = re.compile(
    r"^[-+]?(?:₹|rs\.?|inr)?\(?[-+]?(?:\d[\d,]*)?\.\d{1,2}\)?-?(?:\(?(?:cr|dr)\.?\)?)?$",
    re.IGNORECASE,
)
# Large amounts are sometimes printed in scientific notation: 1.28E7 is 1.28 crore.
# Less than a rupee may be printed without its zero: ".35". After "Rs" the dot ends the word.
CURRENCY_MARK = re.compile(r"(?<![a-z])(?:inr|rs\.?|₹)\s*[-+(]?\s*\.?\d", re.I)
# ".50" is half a rupee, and so is ".5" where a statement drops the zeros at the end.
PLAIN_MONEY = re.compile(r"\d[\d,]*(?:\.\d{1,2})?|(?<![\d.])(?<!rs)\.\d{1,2}(?![\d,.])", re.I)
MONEY = re.compile(r"\d(?:\.\d+)?E\d{1,2}(?!\d)|" + PLAIN_MONEY.pattern, re.I)
SCIENTIFIC = re.compile(r"\D*\d(?:\.\d+)?E\d{1,2}\D*", re.I)  # the whole text is one such number

# Checked in this order: "Value Date" must be tried before "Date", and so on.
HEADINGS: list[tuple[str, re.Pattern[str]]] = [
    ("date", re.compile(r"^(transaction|txn) ?(timestamp|date ?& ?time|time)")),
    ("balance", re.compile(r"balance\b|^bal\b")),  # also "RunningBalance", with its space lost
    ("value_date", re.compile(r"^val(ue)?\.? ?(dt|date)")),
    ("type", re.compile(r"^(dr ?/ ?cr|cr ?/ ?dr|type|txn type|transaction type)\.?$")),
    ("amount", re.compile(r"(withdrawal|debit|dr).*(deposit|credit|cr)")),
    # "withdr" also reads the misspellings that banks print: withdrawl, withdrwal, withdraw
    ("debit", re.compile(r"withdr|debit|^\(?dr\b|paid out|money out")),
    ("credit", re.compile(r"deposit|credit|^\(?cr\b|paid in|money in")),
    (
        "date",
        re.compile(
            r"^((txn|tran|trans|transaction|post|posting|booking)\.? ?)?(posted )?(date|dt)\b"
        ),
    ),
    ("description", re.compile(r"nar+ation|description|particular|remarks|details")),
    ("ref", re.compile(r"\bref|cheque|chq|utr|instr|transaction id|tran id")),
    ("amount", re.compile(r"\bamount\b|\bamt\b")),
]


def heading_field(text: str) -> str | None:
    clean = re.sub(r"\s+", " ", text).strip().lower()
    return next((name for name, pattern in HEADINGS if pattern.search(clean)), None)


def is_table_heading(fields: set[str]) -> bool:
    has_amounts = {"debit", "credit"} <= fields or "amount" in fields
    return bool(fields & {"date", "value_date"}) and "balance" in fields and has_amounts


def parse_date(text: str) -> date | None:
    clean = re.sub(r"\s+", " ", text).lstrip("'\"`\u2018\u2019 ")  # "'12/Mar/2026", as text
    # "March12, 2026": the month is printed against the day
    clean = re.sub(r"^ ?([A-Za-z]{3,9}) ?(\d{1,2}), ?(\d{4})", r"\1 \2, \3", clean)
    # A date too wide for its column is wrapped after a separator: "12-03-" above "2026".
    match = DATE_AT_START.match(clean) or DATE_AT_START.match(re.sub(r"([/.\-]) ", r"\1", clean))
    if not match:
        return None
    for fmt in DATE_FORMATS:
        try:
            parsed = datetime.strptime(match.group(1), fmt).date()
        except ValueError:
            continue
        if 1990 <= parsed.year <= 2100:
            return parsed
    return None


def parse_money(text: str) -> tuple[int, str | None] | None:
    """Paise and the Dr/Cr marker, if one is printed. A minus sign or brackets mean Dr."""
    marked = CURRENCY_MARK.search(text)
    if marked and re.search(r"\d", text[: marked.start()]):
        text = text[marked.start() :]  # figures before "INR 500.00" are not the amount
    clean = re.sub(r"\s", "", text)
    match = MONEY.search(clean)
    if match and "e" in match.group().lower() and not SCIENTIFIC.fullmatch(clean):
        match = PLAIN_MONEY.search(clean)  # "1.00" and then "12E4..." of a narration
    if not match:
        return None
    try:
        paise = int(Decimal(match.group().replace(",", "")) * 100)
    except InvalidOperation:
        return None
    before, after = clean[: match.start()], clean[match.end() :].lower()
    if "dr" in after or "-" in before or "(" in before and ")" in after or after == "-":
        return paise, "D"
    return paise, "C" if "cr" in after else None


def rounding_slack(text: str) -> int:
    """By how many paise a printed amount can differ from the real one: 5 if it is printed
    with one decimal, 50 if with none, 0 if with both."""
    match = MONEY.search(re.sub(r"\s", "", text))
    if not match or "E" in match.group():
        return 0
    decimals = len(match.group().partition(".")[2])
    return {0: 50, 1: 5}.get(decimals, 0)


def signed_money(text: str) -> int | None:
    """A balance: overdrawn (Dr) balances are negative."""
    money = parse_money(text)
    if money is None:
        return None
    return -money[0] if money[1] == "D" else money[0]
