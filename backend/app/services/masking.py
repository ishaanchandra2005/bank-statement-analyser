import re


def mask_number(value: str | None) -> str | None:
    """Hide all but the last four characters of an account or mobile number."""
    if not value:
        return value
    if len(value) <= 4:
        return "X" * len(value)
    return "X" * (len(value) - 4) + value[-4:]


# Words of statements themselves, which say nothing about a customer
PLAIN_WORDS = frozenset(
    """debit debits credit credits dr cr balance bal opening closing total page of brought forward
    carried date value txn tran transaction particulars narration description remarks details ref
    cheque chq no amount withdrawal withdrawals deposit deposits statement summary account number
    period from to upi neft imps rtgs atm nach ach emi int interest charges chgs tax gst sgst cgst
    cash transfer tfr by self pos ecom salary mob bank branch ifsc micr inr rs""".split()
)


def mask_text(text: object) -> str:
    """Every letter as "a" and every digit as "9", except for the words statements are made of.
    The shape of the text stays, and nothing of the customer."""

    def word(match: re.Match[str]) -> str:
        found = match.group()
        return found if found.lower() in PLAIN_WORDS else "a" * len(found)

    return re.sub(r"\d", "9", re.sub(r"[^\W\d_]+", word, str(text)))
