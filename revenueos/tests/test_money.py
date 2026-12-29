from decimal import Decimal as D

import pytest
from hypothesis import given, settings, strategies as st

from revenueos.core.money import CURRENCIES, Money, MoneyError, total

any_currency = st.sampled_from(sorted(CURRENCIES))
whole = st.integers(-10 ** 15, 10 ** 15)


@given(st.lists(whole), any_currency)
def test_sums_are_exact(parts, cur):
    assert total([Money(p, cur) for p in parts], cur).minor == sum(parts)


@given(whole, any_currency)
def test_text_and_back(n, cur):
    m = Money(n, cur)
    assert Money.of(str(m.amount), cur) == m and Money.of(m.amount, cur) == m and m - m == Money(0, cur) and -(-m) == m


@settings(deadline=None)  # the first example is slow when all tests run together
@given(whole, whole, st.sampled_from([(a, b) for a in CURRENCIES for b in CURRENCIES if a != b]))
def test_currencies_never_mix(a, b, pair):
    x, y = Money(a, pair[0]), Money(b, pair[1])
    for f in (lambda: x + y, lambda: x - y, lambda: x < y, lambda: x <= y):
        with pytest.raises(MoneyError):
            f()
    assert x != y


@pytest.mark.parametrize("value,cur", [(0.1, "SAR"), (True, "SAR"), ("10.005", "SAR"), ("1.5", "JPY"), ("abc", "SAR"), ("NaN", "SAR"), ("Infinity", "SAR"), (None, "SAR"), ("12,50", "SAR"), ("1", "XXX")])
def test_refused(value, cur):
    with pytest.raises(MoneyError):
        Money.of(value, cur)


def test_places_and_rounding():
    assert Money.of("10.005", "KWD").minor == 10005 and Money.of("7", "JPY").minor == 7
    assert Money.rounded("0.0741", "SAR").minor == 7 and Money.rounded("0.075", "SAR").minor == 8 and Money.rounded("-0.075", "SAR").minor == -8
    assert str(Money.of("1234.5", "SAR")) == "1,234.50 SAR" and Money.of("0.10", "SAR").amount == D("0.1")
    assert total([Money.of("0.10", "SAR")] * 600_000, "SAR") == Money.of("60000.00", "SAR")  # a float gives 59999.99999940738


def test_nothing_but_money():
    with pytest.raises(MoneyError):
        Money.of("1", "SAR") + 1
    with pytest.raises(MoneyError):
        Money(1.0, "SAR")
