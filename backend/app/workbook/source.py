"""Rebuilds the Excel's accounts from a stored report."""

import re
import tomllib
from datetime import date
from functools import lru_cache
from typing import Any

from app.pipeline.narration import mode_label
from app.settings import BACKEND_DIR
from app.workbook.rows import AccountData, Json, Row

PRIVATE = "private"  # the part of a stored report that only the Excel file shows


@lru_cache
def _short_names() -> dict[str, str]:
    banks = tomllib.loads((BACKEND_DIR / "config" / "banks.toml").read_text())["banks"]
    return {name: bank["short"] for name, bank in banks.items() if "short" in bank}


def short_name(bank: str) -> str:
    return _short_names().get(bank, bank.lower().removesuffix(" limited").replace(" ", "_"))


def shown_name(name: str, number: int) -> str:
    """The file name as CRIF shows it. The password that people add to it is taken out."""
    stem = re.sub(r"\.pdf$", "", name, flags=re.I)
    stem = re.sub(r"^bankStatement\d+_", "", stem)
    stem = re.sub(r"[\s_-]*pass(?:word)?[ _:=-]+\S.*$", "", stem, flags=re.I)
    return f"{stem}~{number}.pdf"


def _shown_number(number: str, bank: str) -> str:
    """SBI hides digits with a small x, which CRIF copies."""
    return number.lower() if short_name(bank) == "sbi" else number


def _shown_profile(profile: Json, number: str) -> Json:
    """On these statements CRIF reads the name above the address as a part of it."""
    bank, address = short_name(profile["bank"]), profile["address"]
    if address and (bank == "ubi" or (bank == "sbi" and number.startswith("X"))):
        return {**profile, "address": f"{profile['name']} {address}"}
    return profile


def _paise(rupees: float) -> int:
    return round(rupees * 100)


def _row(txn: Json) -> Row:
    held = txn.get("balance")
    return Row(
        id=txn["transactionId"],
        day=date.fromisoformat(txn["bookingDate"]),
        amount=_paise(txn["amount"]),
        balance=_paise(held["amount"]) if held else None,
        text=txn["description"],
        code=txn["category"],
        mode=mode_label(txn["description"]),
        party=(txn["creditorName"] or txn["debtorName"]).upper(),
    )


def load_accounts(data: dict[str, Any]) -> list[AccountData]:
    analytics = data["output"]["analytics"]["consumer"]
    details = {
        account["accountId"]: account
        for connection in analytics["base"]["subject"]["connections"]
        for account in connection["accounts"]
    }
    groups = data["output"]["categorizedTransactions"]
    private = data.get(PRIVATE, {}).get("accounts") or [{}] * len(groups)
    return [
        AccountData(
            number=_shown_number(hidden.get("number") or profile["accountId"], profile["bank"]),
            bank=short_name(profile["bank"]),
            profile=_shown_profile(profile, hidden.get("number", "")),
            rows=[_row(txn) for txn in group["transactions"]],
            details=details[group["accountId"]],
            statements=[
                {**file, "name": shown_name(file["name"], number)}
                for number, file in enumerate(hidden.get("files", []), 1)
            ],
        )
        for group, profile, hidden in zip(
            groups, analytics["customerProfile"], private, strict=True
        )
    ]
