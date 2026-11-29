"""Sales tax maths for one document line. Pure functions, no database.

Rules implemented (Sales Tax Act, 1990), all amounts rounded half-up to paisa per line:

* Standard / reduced rate: sales tax = value excluding tax x rate.
* Third Schedule goods: tax is charged on the printed retail price (MRP), which already
  includes the tax, so tax = MRP x qty x rate / (100 + rate). The value excluding tax is
  still the actual sale value. Confirm this treatment with your tax adviser for your items.
* Exempt / zero-rated: no sales tax.
* Further tax (s.3(1A)): extra % on supplies to unregistered buyers, on standard- and
  reduced-rate goods only. The rate is a per-business setting (default 4%).
* Purchases never carry further tax: it is charged by the seller, and the buyer's input
  tax claim is the sales tax shown on the supplier's invoice.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.models import SaleType

PAISA = Decimal("0.01")
HUNDRED = Decimal(100)


def r2(x: Decimal) -> Decimal:
    return x.quantize(PAISA, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class LineAmounts:
    value_excl_tax: Decimal
    sales_tax: Decimal
    further_tax: Decimal
    line_total: Decimal


def compute_line(
    *,
    qty: Decimal,
    unit_price: Decimal,
    discount: Decimal,
    tax_rate: Decimal,
    sale_type: SaleType,
    retail_price: Decimal | None,
    unregistered_buyer: bool,
    further_tax_rate: Decimal,
    is_sale: bool,
) -> LineAmounts:
    gross = qty * unit_price
    if discount > gross:
        raise ValueError("Discount can't exceed the line value")
    value = r2(gross - discount)

    if sale_type in (SaleType.exempt, SaleType.zero_rated):
        tax = r2(Decimal(0))
    elif sale_type == SaleType.third_schedule:
        if retail_price is None:
            raise ValueError("Third Schedule items need a retail price (MRP)")
        tax = r2(retail_price * qty * tax_rate / (HUNDRED + tax_rate))
    else:
        tax = r2(value * tax_rate / HUNDRED)

    further = r2(Decimal(0))
    if is_sale and unregistered_buyer and sale_type in (SaleType.standard, SaleType.reduced):
        further = r2(value * further_tax_rate / HUNDRED)

    return LineAmounts(
        value_excl_tax=value, sales_tax=tax, further_tax=further, line_total=value + tax + further
    )
