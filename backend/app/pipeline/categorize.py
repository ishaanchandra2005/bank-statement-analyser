"""The category of each transaction: learned from Orchestrator, with rules beside it."""

import re
import tomllib
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from statistics import median

from app.pipeline.category_model import CategoryModel, Row, load_model
from app.pipeline.narration import LOAN_INSTALMENT, REVERSAL, counterparty, payment_mode
from app.pipeline.statement import Account, Txn
from app.schemas import RequestConfig
from app.settings import BACKEND_DIR

SELF_TRANSFER = "FA_01"
TITLES = {"mrs", "miss", "shri", "smt", "kumari", "the", "and"}
UNSURE = 0.3  # below this chance the model is guessing, and a rule that matches is better


@dataclass(frozen=True)
class Rules:
    rules: list[tuple[str, str, re.Pattern[str]]]
    default_credit: str
    default_debit: str
    credit_by_mode: dict[str, str]
    debit_by_mode: dict[str, str]


@lru_cache
def load_rules() -> Rules:
    with (BACKEND_DIR / "config" / "categories.toml").open("rb") as handle:
        data = tomllib.load(handle)
    rules = [(r["code"], r["direction"], re.compile(r["pattern"], re.I)) for r in data["rules"]]
    return Rules(
        rules,
        data["default_credit"],
        data["default_debit"],
        data["credit_by_mode"],
        data["debit_by_mode"],
    )


def match_rule(description: str, amount: int) -> str | None:
    direction = "credit" if amount > 0 else "debit"
    # A UPI handle names the payer's app or bank (x@airtel), not what the payment is for.
    text = re.sub(r"@\w+", " ", description.replace("_", " "))
    for code, applies_to, pattern in load_rules().rules:
        if applies_to in (direction, "any") and pattern.search(text):
            return code
    return None


def default_category(mode: str, amount: int) -> str:
    rules = load_rules()
    if amount > 0:
        return rules.credit_by_mode.get(mode, rules.default_credit)
    return rules.debit_by_mode.get(mode, rules.default_debit)


def category_of(description: str, amount: int) -> str:
    return match_rule(description, amount) or default_category(payment_mode(description), amount)


def categorize(accounts: list[Account], config: RequestConfig) -> int:
    """Fill in every transaction. Returns how many were proposed as loan instalments."""
    model = load_model()
    for account in accounts:
        others = [a.profile.account_number for a in accounts if a is not account]
        for txn in account.txns:
            text = txn.search_text or txn.description
            txn.mode = payment_mode(txn.description)
            txn.counterparty = counterparty(txn.description)
            code = match_rule(text, txn.amount)
            txn.matched = code is not None
            txn.category = code or default_category(txn.mode, txn.amount)
            txn.related = _is_related(text, config)
            txn.internal = txn.related or _mentions(text, others)
        if model:
            _use_model(model, account)
        if account.profile.aggregator:  # Orchestrator does not do this for uploaded PDFs
            _mark_self_transfers(account)
    if model:
        return 0  # it has learned instalments too
    return sum(_propose_instalments(account.txns) for account in accounts)


def _use_model(model: CategoryModel, account: Account) -> None:
    """A rule stands only for categories too rare to learn, or where the model is unsure."""
    rows = [
        Row(" ".join((txn.rejoined or txn.description).split()), txn.amount / 100)
        for txn in account.txns
    ]
    chosen = model.categories(rows, account.profile.name, account.profile.aggregator)
    for txn, (code, chance) in zip(account.txns, chosen, strict=True):
        if txn.matched and (chance < UNSURE or txn.category in model.trusted_rules):
            continue
        txn.category = code
        txn.matched = code not in ("ZZ_98", "ZZ_99")


def _mark_self_transfers(account: Account) -> None:
    """The other party has the holder's full name. Part of a name is too often someone else."""
    holder = _name_words(account.profile.name)
    if len("".join(holder)) < 6:
        return
    for txn in account.txns:
        own = holder <= _name_words(txn.counterparty)
        if own and not txn.category.startswith("LO_") and txn.category != REVERSAL:
            txn.category, txn.matched = SELF_TRANSFER, True


def _name_words(name: str) -> set[str]:
    return set(re.findall(r"[a-z]{3,}", name.lower())) - TITLES


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^A-Z0-9]+", " ", text.upper()).split())


def _mentions(text: str, numbers: list[str]) -> bool:
    plain = _plain(text)
    return any(len(n) >= 8 and n.isdigit() and n in plain for n in numbers)


def _is_related(text: str, config: RequestConfig) -> bool:
    for entity in config.related_entities:
        name = _plain(entity.name or "")
        if name and re.search(rf"\b{re.escape(name)}\b", _plain(text)):
            return True
        if _mentions(text, [entity.account_number or "", (entity.mobile or "")[-10:]]):
            return True
    return False


def _propose_instalments(txns: list[Txn]) -> int:
    """The same amount leaving every week or month is an obligation, whatever the text says."""
    groups: dict[int, list[Txn]] = defaultdict(list)
    for txn in txns:
        unnamed = not txn.counterparty or txn.mode == "MANDATE"
        if txn.amount < 0 and not txn.matched and unnamed and not txn.internal:
            groups[txn.amount].append(txn)
    proposed = 0
    for group in groups.values():
        if is_periodic([txn.booking_date for txn in group]):
            proposed += len(group)
            for txn in group:
                txn.category = LOAN_INSTALMENT
    return proposed


def is_periodic(dates: list[date]) -> bool:
    """At least three payments, most of them about a week, a fortnight or a month apart."""
    days = sorted(set(dates))
    if len(days) < 3:
        return False
    gaps = [(after - before).days for before, after in zip(days, days[1:], strict=False)]
    typical = median(gaps)
    windows = [(6, 8), (13, 16), (26, 35)]
    window = next(((low, high) for low, high in windows if low <= typical <= high), None)
    return window is not None and sum(window[0] <= gap <= window[1] for gap in gaps) >= 0.7 * len(
        gaps
    )
