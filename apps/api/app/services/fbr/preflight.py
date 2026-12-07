"""Checks run before an invoice is posted, for businesses with FBR enabled.

A posted invoice can't be edited, so anything FBR is certain to reject is caught here,
while the invoice is still a draft. These mirror FBR's own rules (error codes in
brackets) for the data we hold.
"""

from app.models import Document, Tenant
from app.services.fbr.payload import PROVINCE, registration_no


def problems(doc: Document, tenant: Tenant) -> list[str]:
    out: list[str] = []
    seller = registration_no(tenant.ntn, None)
    if len(seller) != 7:
        out.append("Your business NTN is missing or not 7 digits (Business settings) [0001]")
    if (tenant.province or "") not in PROVINCE:
        out.append("Your business province is missing (Business settings) [0073]")
    if not tenant.address:
        out.append("Your business address is missing (Business settings)")
    if not tenant.fbr_token_encrypted:
        out.append("No PRAL token saved (Business settings → FBR digital invoicing)")
    if doc.party_registration_type == "registered":
        buyer = registration_no(doc.party_ntn, doc.party_cnic)
        if len(buyer) not in (7, 13):
            out.append(f"{doc.party_name} is registered but has no valid NTN/CNIC [0002]")
        elif buyer == seller:
            out.append("You can't invoice your own NTN [0058]")
    for ln in doc.lines:
        if not ln.hs_code:
            out.append(f"Line {ln.line_no} ({ln.description}): HS code missing [0019]")
    return out
