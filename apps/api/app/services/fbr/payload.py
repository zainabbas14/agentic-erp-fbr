"""Map a posted sales invoice to PRAL's DI JSON (Technical Specification v1.12)."""

import re
from decimal import Decimal
from typing import Any

from app.models import Document, SaleType, Tenant

# PRAL's `saleType` strings for our tax treatments.
SALE_TYPE = {
    SaleType.standard: "Goods at standard rate (default)",
    SaleType.reduced: "Goods at Reduced Rate",
    SaleType.third_schedule: "3rd Schedule Goods",
    SaleType.exempt: "Exempt goods",
    SaleType.zero_rated: "Goods at zero-rate",
}

# Sandbox-only `scenarioId`. These follow PRAL's published sandbox scenario list for the
# common cases; check them against the scenarios PRAL assigns your business in IRIS.
SCENARIO = {
    (SaleType.standard, True): "SN001",
    (SaleType.standard, False): "SN002",
    (SaleType.reduced, True): "SN005",
    (SaleType.reduced, False): "SN005",
    (SaleType.exempt, True): "SN006",
    (SaleType.exempt, False): "SN006",
    (SaleType.zero_rated, True): "SN007",
    (SaleType.zero_rated, False): "SN007",
    (SaleType.third_schedule, True): "SN008",
    (SaleType.third_schedule, False): "SN008",
}

PROVINCE = {
    "Sindh": "SINDH",
    "Punjab": "PUNJAB",
    "Khyber Pakhtunkhwa": "KHYBER PAKHTUNKHWA",
    "Balochistan": "BALOCHISTAN",
    "Islamabad Capital Territory": "CAPITAL TERRITORY",
    "Gilgit-Baltistan": "GILGIT BALTISTAN",
    "Azad Jammu and Kashmir": "AZAD JAMMU AND KASHMIR",
}


def registration_no(ntn: str | None, cnic: str | None) -> str:
    """PRAL takes 7-digit NTN or 13-digit CNIC; our NTNs may carry a check digit."""
    if ntn:
        return re.sub(r"\D", "", ntn)[:7]
    return cnic or ""


def _num(x: Decimal) -> float:
    # JSON numbers; amounts are already rounded to paisa (qty to 3 dp) in the database.
    return float(x)


def _rate(sale_type: SaleType, rate: Decimal) -> str:
    if sale_type == SaleType.exempt:
        return "Exempt"
    return f"{rate.normalize():f}%"


def build(doc: Document, tenant: Tenant, *, sandbox: bool) -> dict[str, Any]:
    registered = doc.party_registration_type == "registered"
    seller_province = PROVINCE.get(tenant.province or "", "")
    payload: dict[str, Any] = {
        "invoiceType": "Sale Invoice",
        "invoiceDate": doc.doc_date.isoformat(),
        "sellerNTNCNIC": registration_no(tenant.ntn, None),
        "sellerBusinessName": tenant.name,
        "sellerProvince": seller_province,
        "sellerAddress": tenant.address or "",
        "buyerNTNCNIC": registration_no(doc.party_ntn, doc.party_cnic),
        "buyerBusinessName": doc.party_name or "",
        # A walk-in buyer often has no province on file: the supply is within the seller's.
        "buyerProvince": PROVINCE.get(doc.party_province or "", seller_province),
        "buyerAddress": doc.party_address or "-",
        "buyerRegistrationType": "Registered" if registered else "Unregistered",
        "invoiceRefNo": doc.number or "",
        "items": [
            {
                "hsCode": ln.hs_code or "",
                "productDescription": ln.description,
                "rate": _rate(ln.sale_type, ln.tax_rate),
                "uoM": ln.uom,
                "quantity": _num(ln.qty),
                "totalValues": _num(ln.line_total),
                "valueSalesExcludingST": _num(ln.value_excl_tax),
                "fixedNotifiedValueOrRetailPrice": _num(ln.retail_price * ln.qty)
                if ln.sale_type == SaleType.third_schedule and ln.retail_price is not None
                else 0.0,
                "salesTaxApplicable": _num(ln.sales_tax),
                "salesTaxWithheldAtSource": _num(ln.tax_withheld),
                "extraTax": _num(ln.extra_tax) if ln.extra_tax else "",
                "furtherTax": _num(ln.further_tax),
                "sroScheduleNo": ln.sro_schedule_no or "",
                "fedPayable": _num(ln.fed_payable),
                "discount": _num(ln.discount),
                "saleType": SALE_TYPE[ln.sale_type],
                "sroItemSerialNo": ln.sro_item_serial_no or "",
            }
            for ln in doc.lines
        ],
    }
    if sandbox:
        first = doc.lines[0].sale_type if doc.lines else SaleType.standard
        payload["scenarioId"] = SCENARIO[(first, registered)]
    return payload
