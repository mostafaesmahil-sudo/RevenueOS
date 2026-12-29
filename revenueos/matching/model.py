"""The things the matching engine works on. Amounts are whole numbers of the smallest unit, never floats."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, time

RULES = {"R1": "reference, amount, currency and date", "R2": "the same, plus terminal, authorisation code or time", "R3": "settlement total", "R4": "provider settlement rule", "R5": "shared batch or terminal number",
         "R6": "amounts only", "R8": "amount and date, no reference", "R9": "reversal in the same source", "M": "matched by hand, by two people"}
TIMING, UNRESOLVED, LEAKAGE, NOT_CARD = "timing difference", "unresolved variance", "potential leakage", "not card money"
NO_FILE = "no file for these days"  # the other file starts later or stops earlier, so there is nothing to compare: no difference
LOSS = "confirmed loss"  # only two people can call it this, never the engine


@dataclass(slots=True)
class Item:
    """One sale, provider record or bank line."""
    id: object
    label: str
    date: date
    minor: int
    currency: str
    kind: str = "sale"
    time: time | None = None
    ref: str = ""
    auth: str = ""
    terminal: str = ""
    batch: str = ""
    merchant: str = ""
    scheme: str = ""
    posting: date | None = None
    fee: int = 0
    vat: int = 0
    entity: object = None
    provider: object = None
    account: object = None  # the bank account of a line
    text: str = ""
    card: bool = True       # a POS sale paid by card; cash is counted, but not looked for at the provider
    fee_known: bool = True  # False: the file does not show it, which is not the same as zero
    vat_known: bool = True
    category: str = ""      # credit, debit, international...; often not in the file
    branch: object = ""
    channel: str = ""       # the mobile application, the shops, the website...
    margin: bool = False    # just outside the period: it may complete a match, but is not reported on its own


@dataclass(slots=True)
class Settlement:
    id: object
    label: str
    due: date
    currency: str
    gross: int
    fee: int
    vat: int
    net: int
    terminals: frozenset = frozenset()
    batches: frozenset = frozenset()
    merchants: frozenset = frozenset()
    scheme: str = ""
    entity: object = None
    provider: object = None
    account: object = None  # when the rule names the account this provider pays into
    members: tuple = ()
    basis: str = ""                 # "net" or "gross" when a provider rule says how the bank pays; "" when not known
    approved: bool | None = None    # None: the provider's own file gave the settlement. False: grouped by a rule nobody approved yet
    margin: bool = False
    key: str = ""                   # its name from run to run
    rest: object = None             # the provider's own weekend and holidays, when its rule names a calendar
    cut: bool = False               # it holds sales of the first or the last day of the card file, so a part of it may be missing there
    says: frozenset = frozenset()   # words that every deposit of this provider carries on the statement, for example the name of a payment gateway


@dataclass(slots=True)
class Match:
    step: int
    rule: str
    type: str
    left: list                      # (id, part, amount). part is "" for a transaction; "net", "gross" or "charges" for a settlement
    right: list
    final: bool
    why: str
    difference: int = 0
    days: int = 0
    decision: object = None         # the approved decision behind it, if people made it


@dataclass(slots=True)
class Finding:
    step: int
    kind: str
    text: str
    key: str = ""                   # for a finding that belongs to no record


@dataclass(slots=True)
class Open:
    step: int
    side: str                       # pos, provider, settlement or bank
    id: object
    minor: int
    cls: str
    finding: int | None = None
    decision: object = None


@dataclass(slots=True)
class Result:
    matches: list = field(default_factory=list)
    open: list = field(default_factory=list)
    findings: list = field(default_factory=list)

    def find(self, step, kind, text, key=""):
        self.findings.append(Finding(step, kind, text, key))
        return len(self.findings) - 1


@dataclass(frozen=True, slots=True)
class Limits:
    """The limits of the rules. They are saved with every run."""
    sale_days: int = 2              # POS date to provider date
    sale_minutes: int = 60          # to tell two equal sales apart by their time
    bank_before: int = 1            # a credit may be one day early
    bank_after: int = 4
    quoted_after: int = 10          # when the bank line quotes the batch or the terminal
    net_minor: int = 6              # rounding of net totals
    short_percent: int = 10         # a smaller gap is a short payment; a larger one is a part still to come
    overdue_days: int = 1           # business days
    weekend: tuple = (5, 6)         # Friday and Saturday (1 = Monday)
    holidays: tuple = ()


def money(minor, currency):
    from ..core.money import Money
    return str(Money(minor, currency)).rsplit(" ", 1)[0]
