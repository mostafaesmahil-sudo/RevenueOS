"""Exact money. An amount never exists without its currency, and never passes through a float."""
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

# Decimals of each currency (ISO 4217). The same list is loaded into the currency table.
CURRENCIES = {"SAR": 2, "AED": 2, "QAR": 2, "EGP": 2, "USD": 2, "EUR": 2, "GBP": 2, "KWD": 3, "BHD": 3, "OMR": 3, "JOD": 3, "JPY": 0}


class MoneyError(ValueError):
    pass


def places(currency):
    try:
        return CURRENCIES[currency]
    except KeyError:
        raise MoneyError(f"Unknown currency {currency!r}") from None


def _decimal(value):
    if isinstance(value, (bool, float)):
        raise MoneyError("Money must come from text, a whole number or a Decimal, never from a float")
    try:
        d = Decimal(value.strip() if isinstance(value, str) else value)
    except (InvalidOperation, TypeError, ValueError):
        raise MoneyError(f"Not an amount: {value!r}") from None
    if not d.is_finite():
        raise MoneyError(f"Not an amount: {value!r}")
    return d


@dataclass(frozen=True, slots=True)
class Money:
    """A whole number of the smallest unit (halala, cent, fils) and its currency."""
    minor: int
    currency: str

    def __post_init__(self):
        places(self.currency)
        if type(self.minor) is not int:
            raise MoneyError("The smallest unit is always a whole number")

    @classmethod
    def of(cls, value, currency):
        """Exact, or refused: 10.005 SAR is an error here, not 10.01."""
        scaled = _decimal(value).scaleb(places(currency))
        if scaled != scaled.to_integral_value():
            raise MoneyError(f"{value} has more decimals than {currency} allows")
        return cls(int(scaled), currency)

    @classmethod
    def rounded(cls, value, currency, rounding=ROUND_HALF_UP):
        """For calculated amounts such as fees, where rounding is a stated rule."""
        return cls(int(_decimal(value).scaleb(places(currency)).to_integral_value(rounding)), currency)

    @property
    def amount(self):
        return Decimal(self.minor).scaleb(-places(self.currency))

    def _same(self, other):
        if not isinstance(other, Money):
            raise MoneyError("Money can only be combined with money")
        if other.currency != self.currency:
            raise MoneyError(f"{self.currency} and {other.currency} cannot be combined without a recorded conversion")

    def __add__(self, other):
        self._same(other)
        return Money(self.minor + other.minor, self.currency)

    def __sub__(self, other):
        self._same(other)
        return Money(self.minor - other.minor, self.currency)

    def __neg__(self):
        return Money(-self.minor, self.currency)

    def __abs__(self):
        return Money(abs(self.minor), self.currency)

    def __lt__(self, other):
        self._same(other)
        return self.minor < other.minor

    def __le__(self, other):
        self._same(other)
        return self.minor <= other.minor

    def __str__(self):
        return f"{self.amount:,.{places(self.currency)}f} {self.currency}"


def total(items, currency):
    """The sum of nothing is zero of a known currency."""
    out = Money(0, currency)
    for x in items:
        out = out + x
    return out
