"""The day a deposit is expected: the cut-off, the provider's working days, its weekend and its holidays."""
from datetime import timedelta


def is_rest(day, weekend, holidays):
    return day.isoweekday() in weekend or day.isoformat() in holidays


def expected(sold, at, cutoff, days, weekend=(), holidays=()):
    """A sale after the cut-off counts as the next day. at may be missing: then the sale counts on its own date."""
    if len(set(weekend)) > 6:
        raise ValueError("A week needs at least one working day")
    day = sold + timedelta(days=1) if at and cutoff and at > cutoff else sold
    for _ in range(days):
        day += timedelta(days=1)
        while is_rest(day, weekend, holidays):
            day += timedelta(days=1)
    while is_rest(day, weekend, holidays):
        day += timedelta(days=1)
    return day
