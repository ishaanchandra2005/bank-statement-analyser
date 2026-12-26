"""Account holder details from the text printed above the transaction table."""

import re
import tomllib
from datetime import date
from functools import lru_cache

from app.pipeline.parsers.values import DATE_PATTERN, parse_date
from app.pipeline.statement import Profile
from app.settings import BACKEND_DIR

ACCOUNT = re.compile(
    r"\b(?:a/?c|account|acct)\.?\s*(?:no|number|num)?\b\.?\s*[:\-]?\s*([\dXx*]{4,}\d{3,})\b", re.I
)
IFSC = re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b")
PAN = re.compile(r"\b[A-Z]{3}[ABCFGHJLPT][A-Z]\d{4}[A-Z]\b")
EMAIL = re.compile(r"[\w.+*-]+@[\w-]+\.[\w.]+")
MOBILE = re.compile(
    r"(?:mobile|phone|contact)[^\d+\n]{0,20}((?:\+?91[- ]?)?[6-9][\dXx*]{4} ?[\dXx*]{4}\d)\b",
    re.I,
)
BRANCH_CONTACT = re.compile(r"\bbranch (?:e-?mail|phone|mobile|contact)\b.*", re.I)
NAME = re.compile(
    r"(?:account holder(?:'s)?(?: name)?|account name|customer name|^name)"
    r"\s*[:\-]?\s+([A-Z][A-Z .&]{2,60})",
    re.I | re.M,
)
# "KUSUMA TRADERS   Account No. 123": the name has no label of its own.
NAME_BESIDE_ACCOUNT = re.compile(r"^([A-Z][A-Z .&]{2,60}?) +(?:Account|A/c) No\b", re.M)
# Axis prints the name above "Joint Holder", and the address after that label.
AXIS_HOLDER = re.compile(r"^(.+)\nJoint Holder :-(.*(?:\n(?!Customer No).*){0,3})", re.M)
BANK_EMAIL = re.compile(r"@[\w.-]*(bank|sbi\.co)", re.I)
TITLE_NAME = re.compile(r"^((?:mr|mrs|ms|m/s|shri|smt)\b\.? ?[A-Z][A-Z .&]{2,60})", re.I | re.M)
TYPE = re.compile(r"\b(savings?|current|overdraft|cash credit|salary)\b", re.I)
PERIOD = re.compile(rf"({DATE_PATTERN})\s*(?:to|-|–)\s*(?:date)?\s*[:\-]?\s*({DATE_PATTERN})", re.I)
NEXT_LABEL = re.compile(
    r"\s+(?:address|branch|account|customer|cif|ifsc|micr|currency|period|email|mobile|pan|date)\b.*",
    re.I,
)

TABLE_LABELS = {
    "name": "name",
    "dob": "dob",
    "mobile": "mobile",
    "email": "email",
    "pan": "pan",
    "address": "address",
    "ifsc": "ifsc",
    "facility": "facility",
    "opening date": "opening_date",
}


@lru_cache
def _banks() -> list[tuple[str, str, list[str]]]:
    with (BACKEND_DIR / "config" / "banks.toml").open("rb") as handle:
        banks = tomllib.load(handle)["banks"]
    return [(name, bank["ifsc"], bank["names"]) for name, bank in banks.items()]


def find_account_number(text: str) -> str:
    match = ACCOUNT.search(text)
    return match.group(1).upper() if match else ""


def read_profile(text: str) -> Profile:
    """Details from free text, replaced by any that came from a labelled table."""
    profile = _from_text(text)
    table = dict(re.findall(r"^@([^:\n]+): ?(.*)$", text, re.M))
    joined = {label.lower(): value for label, value in table.items()}
    for label, attribute in TABLE_LABELS.items():
        if label in joined:
            setattr(profile, attribute, joined[label])
    for attribute in ("email", "pan", "ifsc", "dob", "mobile"):  # wrapped inside their cells
        if attribute in joined:
            setattr(profile, attribute, joined[attribute].replace(" ", ""))
    profile.facility = profile.facility.replace("_ ", "_")  # wrapped inside its cell
    if "account sub type" in joined:
        kind = [joined.get("account type", ""), joined["account sub type"]]
        profile.aggregator = True
        profile.account_type = "-".join(part.upper() for part in kind if part)
    return profile


def statement_period(text: str) -> tuple[date, date] | None:
    """The period that the text above a table gives for the statement."""
    period = PERIOD.search(text)
    start, end = (
        (parse_date(period.group(1)), parse_date(period.group(2))) if period else (None, None)
    )
    return (start, end) if start and end and start <= end else None


def _from_text(text: str) -> Profile:
    own = BRANCH_CONTACT.sub("", text)  # the branch's phone and email are not the customer's
    ifsc = _find(IFSC, text)
    return Profile(
        bank=_bank(ifsc, text),
        account_number=find_account_number(text),
        account_type=_account_type(text),
        name=_name(text),
        address=_address(text),
        dob=_labelled_date(r"(?:dob|date of birth)", text),
        mobile=re.sub(r"^\+91(?=\d{10}$)", "", _find(MOBILE, own)),
        email=next((e for e in EMAIL.findall(own) if not BANK_EMAIL.search(e)), ""),
        pan=_find(PAN, text),
        ifsc=ifsc,
        opening_date=_labelled_date(r"(?:a/?c|account) open(?:ing)?(?: date)?", text),
        period=statement_period(text),
    )


def _find(pattern: re.Pattern[str], text: str) -> str:
    match = pattern.search(text)
    return match.group(match.lastindex or 0).strip() if match else ""


def _bank(ifsc: str, text: str) -> str:
    lowered = text.lower()
    for name, prefix, _names in _banks():
        if ifsc.startswith(prefix):
            return name
    return next(
        (n for n, _p, names in _banks() if any(x in lowered for x in names)), "UNKNOWN BANK"
    )


def _account_type(text: str) -> str:
    if re.search(r"\b(product|scheme)\b.*?\bCA\b", text, re.I):
        return "CURRENT"
    kind = _find(TYPE, text).lower()
    if not kind and re.search(r"\bproduct\b.*\bSB\b", text, re.I):
        return "SAVINGS"
    return {"saving": "SAVINGS", "salary": "SAVINGS"}.get(kind, kind.upper().replace(" ", "-"))


def _name(text: str) -> str:
    axis = AXIS_HOLDER.search(text)
    name = (
        _labelled("@holder", text)
        or (axis[1] if axis else "")
        or _find(NAME, text)
        or _find(NAME_BESIDE_ACCOUNT, text)
        or _find(TITLE_NAME, text)
        or _labelled("@address heading", text)
    )
    return " ".join(NEXT_LABEL.sub("", name).split())


def _address(text: str) -> str:
    if axis := AXIS_HOLDER.search(text):
        return " ".join(re.sub(r"Scheme :.*", "", axis[2]).split())
    if labelled := _labelled("address", text):
        return labelled
    block = _labelled("@address block", text)
    return block.removeprefix(_name(text)).strip()  # some banks print the name above it


def _labelled(label: str, text: str) -> str:
    match = re.search(rf"^\s*{label}\s*[:\-]\s*(.+)$", text, re.I | re.M)
    return match.group(1).strip() if match else ""


def _labelled_date(label: str, text: str) -> str:
    match = re.search(rf"{label}\s*[:\-]?\s*({DATE_PATTERN})", text, re.I)
    parsed = parse_date(match.group(1)) if match else None
    return parsed.isoformat() if parsed else ""
