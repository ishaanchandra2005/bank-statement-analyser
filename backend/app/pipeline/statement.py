"""What the parsers produce. Money is whole paise; debits are negative."""

from dataclasses import dataclass, field
from datetime import date
from typing import Any


@dataclass
class Txn:
    booking_date: date
    value_date: date | None
    description: str
    amount: int
    balance: int | None
    mode: str = "OTHER"
    counterparty: str = ""
    category: str = ""
    txn_id: str = ""
    internal: bool = False  # to or from a related entity or another account in this request
    related: bool = False  # to or from a related entity named by the user
    matched: bool = True  # False when no category rule applied and a default was used
    bounced: bool = False  # a returned cheque or payment on a bank's own statement
    rejoined: str = ""  # the description without the spaces left by wrapped lines
    search_text: str = ""  # what the category rules read, if it differs from the description


@dataclass
class Profile:
    bank: str = ""
    account_number: str = ""
    account_type: str = ""
    facility: str = ""
    name: str = ""
    address: str = ""
    dob: str = ""
    mobile: str = ""
    email: str = ""
    pan: str = ""
    ifsc: str = ""
    opening_date: str = ""
    period: tuple[date, date] | None = None
    aggregator: bool = False  # an Account Aggregator statement, not one from the bank itself

    @property
    def holder(self) -> str:
        """CRIF's account type for a bank's own statement."""
        business = self.account_type in ("CURRENT", "OVERDRAFT", "CASH-CREDIT")
        return "corporate" if business else "individual"


@dataclass
class MissingCounts:
    type: int = 0
    start_date: int = 0
    value_date: int = 0
    timestamp: int = 0
    amount: int = 0
    balance: int = 0


@dataclass
class Account:
    profile: Profile
    txns: list[Txn] = field(default_factory=list)
    account_id: str = ""
    files: list[dict[str, Any]] = field(default_factory=list)  # the PDFs it was read from

    @property
    def _period(self) -> tuple[date, date] | None:
        """CRIF counts the printed period only on Account Aggregator statements."""
        return self.profile.period if self.profile.aggregator else None

    @property
    def start(self) -> date:
        first = min(txn.booking_date for txn in self.txns)
        return min(first, self._period[0]) if self._period else first

    @property
    def end(self) -> date:
        last = max(txn.booking_date for txn in self.txns)
        return max(last, self._period[1]) if self._period else last


@dataclass
class Facts:
    """How a file was read, for checking many files at once. Nothing of the customer."""

    readers: list[str] = field(default_factory=list)  # per page: grid, words, centred or none
    headings: list[str] = field(default_factory=list)  # the first table heading, as printed
    characters: int = 0
    text_pages: int = 0  # pages with text that can be read
    image_pages: int = 0  # pages that are only a picture
    dates_from_neighbours: int = 0  # rows without a printed date, dated by the row before
    uncertain_dates: int = 0  # of those, the rows whose neighbours have different dates
    out_of_order: int = 0  # rows whose balances follow only in another order than printed
    overdrawn_unsigned: int = 0  # balances below zero that are printed without a sign
    direction_from_balance: int = 0  # rows whose balance moves against their column
    page_gaps: int = 0  # pages that, by the bank's own figures, do not go on from the last
    restarts: int = 0  # rows that begin a further statement, not checked against the row before
    amount_in_text: int = 0  # amounts printed as one word with the narration before them
    zero_rows: int = 0  # rows whose only figures are 0.00, left out
    undone_at_once: int = 0  # rows of payments taken back at once, printed with one balance
    odd_balances: int = 0  # balances that are not of the series, while the rows around add up
    notes: int = 0  # rows without an amount beside which the balance does not move
    checked: int = 0  # rows whose balance could be compared with the row before
    wrong_figures: list[str] | None = None  # printed totals that differ; None if none to compare


@dataclass
class ParsedFile:
    accounts: list[Account]
    missing: MissingCounts
    mismatches: int  # rows whose balance does not follow from the row before
    facts: Facts = field(default_factory=Facts)
