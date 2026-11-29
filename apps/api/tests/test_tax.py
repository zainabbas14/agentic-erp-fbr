"""Pure tax-maths tests: no database."""

from decimal import Decimal as D

import pytest

from app.models import SaleType
from app.services.numbering import fiscal_year
from app.services.tax import compute_line


def calc(**kw: object) -> tuple[D, D, D, D]:
    args: dict[str, object] = {
        "qty": D("10"),
        "unit_price": D("100"),
        "discount": D("0"),
        "tax_rate": D("18"),
        "sale_type": SaleType.standard,
        "retail_price": None,
        "unregistered_buyer": False,
        "further_tax_rate": D("4"),
        "is_sale": True,
        **kw,
    }
    a = compute_line(**args)  # type: ignore[arg-type]
    return a.value_excl_tax, a.sales_tax, a.further_tax, a.line_total


def test_standard_rate_registered_buyer() -> None:
    assert calc() == (D("1000.00"), D("180.00"), D("0"), D("1180.00"))


def test_further_tax_on_unregistered_buyer() -> None:
    assert calc(unregistered_buyer=True) == (D("1000.00"), D("180.00"), D("40.00"), D("1220.00"))


def test_discount_reduces_taxable_value() -> None:
    assert calc(discount=D("100")) == (D("900.00"), D("162.00"), D("0"), D("1062.00"))


def test_exempt_and_zero_rated_have_no_tax_or_further_tax() -> None:
    for st in (SaleType.exempt, SaleType.zero_rated):
        assert calc(sale_type=st, tax_rate=D("0"), unregistered_buyer=True) == (
            D("1000.00"),
            D("0"),
            D("0"),
            D("1000.00"),
        )


def test_third_schedule_taxed_on_retail_price_inclusive() -> None:
    # MRP 118 x 10 = 1180 includes tax; tax = 1180 x 18/118 = 180, sold at 90 each.
    v, t, f, total = calc(
        sale_type=SaleType.third_schedule,
        unit_price=D("90"),
        retail_price=D("118"),
        unregistered_buyer=True,
    )
    assert (v, t, f) == (D("900.00"), D("180.00"), D("0"))  # no further tax on 3rd Schedule
    assert total == D("1080.00")


def test_purchases_never_carry_further_tax() -> None:
    assert calc(unregistered_buyer=True, is_sale=False)[2] == D("0")


def test_rounding_is_half_up_per_line() -> None:
    # 3 x 33.335 = 100.005 -> 100.01; 18% = 18.0018 -> 18.00
    assert calc(qty=D("3"), unit_price=D("33.335")) == (
        D("100.01"),
        D("18.00"),
        D("0"),
        D("118.01"),
    )


def test_discount_larger_than_value_rejected() -> None:
    with pytest.raises(ValueError, match="Discount"):
        calc(discount=D("5000"))


@pytest.mark.parametrize(
    ("d", "fy"), [("2026-06-30", "2526"), ("2026-07-01", "2627"), ("2027-01-15", "2627")]
)
def test_pakistan_fiscal_year(d: str, fy: str) -> None:
    from datetime import date

    assert fiscal_year(date.fromisoformat(d)) == fy
