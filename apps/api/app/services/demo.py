"""'Try the live demo': a private, pre-filled sandbox business for each visitor.

Each click creates a new tenant flagged `is_demo` with a throwaway owner account, then fills
it through the same service functions the API uses (so stock, tax, ledger, numbering, FBR
queueing and the WhatsApp agent all behave exactly as for a real business). Row-level
security keeps every visitor in their own sandbox. The worker deletes expired sandboxes via
the `demo_purge_expired()` database function.
"""

import secrets
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.ai import agent
from app.core import crypto
from app.core.config import get_settings
from app.core.db import set_context
from app.core.security import hash_password
from app.models import (
    DocType,
    Membership,
    MovementKind,
    Party,
    PaymentDirection,
    PaymentMethod,
    Product,
    Role,
    Tenant,
    User,
    Warehouse,
)
from app.schemas import PartyIn, ProductIn
from app.schemas.documents import AllocationIn, DocumentUpdate, LineIn, PaymentIn
from app.services import documents, payments, stock
from app.services import whatsapp as wa


class DemoUnavailable(Exception):
    pass


# sku, name, uom, hs code, sale price, cost, opening qty, reorder level, (sale type, MRP)
CATALOG: list[tuple[str, str, str, str, str, str, int, int, tuple[str, str] | None]] = [
    ("RICE-5KG", "Basmati rice 5kg", "KG", "1006.3010", "1850", "1520", 160, 40, None),
    ("SUGAR-1KG", "Sugar 1kg", "KG", "1701.9910", "155", "138", 400, 100, None),
    ("OIL-1L", "Cooking oil 1L", "Liter", "1507.9000", "560", "495", 120, 30, None),
    ("FLOUR-10KG", "Chakki flour 10kg", "KG", "1101.0010", "1240", "1090", 90, 25, None),
    (
        "TEA-900G",
        "Tea leaves 900g",
        "Numbers, pieces, units",
        "0902.3000",
        "1650",
        "1420",
        60,
        20,
        None,
    ),
    ("GHEE-1KG", "Banaspati ghee 1kg", "KG", "1516.2000", "590", "520", 80, 25, None),
    ("DAAL-MASOOR", "Masoor lentils 1kg", "KG", "0713.4000", "330", "285", 10, 40, None),
    (
        "JUICE-1L",
        "Mango juice 1L",
        "Liter",
        "2009.8990",
        "255",
        "190",
        150,
        40,
        ("third_schedule", "320"),
    ),
    (
        "SALT-800G",
        "Iodised salt 800g",
        "Numbers, pieces, units",
        "2501.0010",
        "65",
        "52",
        300,
        60,
        None,
    ),
    ("SOAP-BAR", "Bath soap bar", "Numbers, pieces, units", "3401.1100", "120", "96", 40, 50, None),
]

CUSTOMERS = [
    dict(
        code="C-001",
        name="Madina Cash & Carry",
        registration_type="registered",
        ntn="1234567",
        strn="1234567890123",
        province="Sindh",
        address="Shop 3, Tariq Road, Karachi",
        payment_terms_days=30,
        whatsapp="+923001234567",
        credit_limit="900000",
    ),
    dict(
        code="C-002",
        name="Bismillah General Store",
        province="Sindh",
        address="Block 13, Gulshan-e-Iqbal, Karachi",
        whatsapp="+923211234567",
    ),
    dict(
        code="C-003",
        name="Karachi Grocers",
        registration_type="registered",
        ntn="2345678",
        strn="2345678901234",
        province="Sindh",
        address="Saddar, Karachi",
        payment_terms_days=15,
        whatsapp="+923331234567",
    ),
    dict(
        code="C-004",
        name="Hyderabad Wholesale",
        registration_type="registered",
        ntn="3456789",
        province="Sindh",
        address="Latifabad, Hyderabad",
        payment_terms_days=30,
    ),
]
SUPPLIER = dict(
    code="S-001",
    name="Punjab Rice Mills",
    is_customer=False,
    is_supplier=True,
    registration_type="registered",
    ntn="7654321",
    province="Punjab",
    address="Gujranwala",
    payment_terms_days=45,
)

# (days ago, customer index, [(sku, qty), ...]). Spread over ~6 weeks so the dashboard has
# a trend, one invoice overdue and one partly paid.
INVOICES: list[tuple[int, int, list[tuple[str, int]]]] = [
    (44, 0, [("RICE-5KG", 20), ("OIL-1L", 24)]),
    (38, 3, [("FLOUR-10KG", 15), ("SUGAR-1KG", 60)]),
    (29, 1, [("SALT-800G", 40), ("TEA-900G", 4), ("JUICE-1L", 24)]),
    (26, 2, [("RICE-5KG", 12), ("GHEE-1KG", 20)]),
    (22, 0, [("SUGAR-1KG", 80), ("OIL-1L", 18), ("TEA-900G", 6)]),
    (18, 1, [("JUICE-1L", 36), ("SALT-800G", 30)]),
    (15, 2, [("FLOUR-10KG", 10), ("DAAL-MASOOR", 12)]),
    (11, 0, [("RICE-5KG", 25), ("GHEE-1KG", 12)]),
    (8, 3, [("SUGAR-1KG", 50), ("OIL-1L", 12)]),
    (5, 1, [("TEA-900G", 3), ("SOAP-BAR", 24)]),
    (3, 2, [("RICE-5KG", 18), ("JUICE-1L", 24)]),
    (1, 0, [("SUGAR-1KG", 40), ("FLOUR-10KG", 8)]),
]

WHATSAPP = [
    (
        "923001234567",
        "Madina Cash & Carry",
        "Salam, kal tak 10 bori basmati rice aur 2 dozen mango juice bhej dein",
    ),
    (
        "923211234567",
        "Bismillah Store",
        "Assalam o alaikum, need 30 cooking oil and 12 sugar for the shop",
    ),
]


def start(db: Session) -> tuple[User, uuid.UUID]:
    """Create and fill a demo business. Caller commits and issues tokens."""
    s = get_settings()
    if not s.demo_enabled:
        raise DemoUnavailable("The live demo is turned off on this server.")
    live = int(db.execute(text("SELECT demo_live_count()")).scalar() or 0)
    if live >= s.demo_max_live:
        raise DemoUnavailable("The demo is busy right now. Please try again in a little while.")

    tenant_id, user_id = uuid.uuid4(), uuid.uuid4()
    set_context(db, tenant_id=tenant_id, user_id=user_id)
    mock_token = f"mock-demo-{secrets.token_hex(8)}"
    tenant = Tenant(
        id=tenant_id,
        name="Al-Noor Traders (demo)",
        ntn="8885801-2",
        strn="8885801234567",
        province="Sindh",
        address="Plot 14, Jodia Bazaar, Karachi",
        is_demo=True,
        demo_expires_at=datetime.now(UTC) + timedelta(hours=s.demo_ttl_hours),
        # Demo invoices go to the mock PRAL server (the demo server's FBR_API_BASE).
        fbr_enabled=True,
        fbr_environment="sandbox",
        fbr_token_encrypted=crypto.encrypt(mock_token),
        fbr_token_hint=crypto.hint(mock_token),
        whatsapp_phone_number_id=f"sim-{tenant_id.hex[:16]}",
    )
    user = User(
        id=user_id,
        email=f"demo-{tenant_id.hex[:12]}@demo.invalid",
        full_name="Demo Owner",
        # Nobody knows this password: the visitor holds tokens only, until the sandbox expires.
        password_hash=hash_password(secrets.token_urlsafe(32)),
    )
    db.add_all([tenant, user])
    db.flush()
    db.add(Membership(tenant_id=tenant_id, user_id=user_id, role=Role.owner))
    db.add(Warehouse(tenant_id=tenant_id, code="MAIN", name="Jodia Bazaar godown", is_default=True))
    db.flush()
    _fill(db, tenant, user_id)
    return user, tenant_id


def _fill(db: Session, tenant: Tenant, user_id: uuid.UUID) -> None:
    actor = documents.Actor(tenant=tenant, user_id=user_id)
    today = date.today()

    products: dict[str, Product] = {}
    for sku, name, uom, hs, price, cost, _, reorder, special in CATALOG:
        fields: dict[str, object] = dict(
            sku=sku,
            name=name,
            uom=uom,
            hs_code=hs,
            sale_price=price,
            purchase_price=cost,
            reorder_level=reorder,
        )
        if special:
            fields.update(sale_type=special[0], retail_price=special[1])
        p = Product(tenant_id=tenant.id, **ProductIn.model_validate(fields).model_dump())
        db.add(p)
        products[sku] = p
    customers = [
        Party(tenant_id=tenant.id, **PartyIn.model_validate(c).model_dump()) for c in CUSTOMERS
    ]
    supplier = Party(tenant_id=tenant.id, **PartyIn.model_validate(SUPPLIER).model_dump())
    db.add_all([*customers, supplier])
    db.flush()

    wh = stock.default_warehouse(db, tenant.id)
    stock.post(
        db,
        tenant_id=tenant.id,
        user_id=user_id,
        kind=MovementKind.opening,
        warehouse_id=wh.id,
        lines=[
            stock.Line(product_id=products[sku].id, qty=D(qty), unit_cost=D(cost))
            for sku, _, _, _, _, cost, qty, _, _ in CATALOG
        ],
        note="Opening stock",
    )

    def draft(doc_type: DocType, party: Party, lines: list[tuple[str, int]], on: date) -> uuid.UUID:
        body = DocumentUpdate(
            party_id=party.id,
            doc_date=on,
            lines=[LineIn(product_id=products[sku].id, qty=D(q)) for sku, q in lines],
        )
        return documents.create_draft(db, actor, doc_type, body).id

    # A purchase that went all the way: order -> goods received -> supplier bill.
    po = documents.issue_or_post(
        db,
        actor,
        draft(
            DocType.purchase_order,
            supplier,
            [("RICE-5KG", 60), ("DAAL-MASOOR", 40)],
            today - timedelta(days=35),
        ),
    )
    grn = documents.convert(db, actor, po, DocType.goods_receipt)
    grn = documents.issue_or_post(db, actor, grn.id)
    bill = documents.convert(db, actor, grn, DocType.purchase_bill)
    documents.issue_or_post(db, actor, bill.id)

    invoices = []
    for days_ago, who, lines in INVOICES:
        doc_id = draft(
            DocType.sales_invoice, customers[who], lines, today - timedelta(days=days_ago)
        )
        invoices.append(documents.issue_or_post(db, actor, doc_id))

    # The oldest invoice is paid in full; Madina's second one is part-paid.
    first, part = invoices[0], invoices[4]
    payments.record(
        db,
        actor,
        PaymentIn(
            direction=PaymentDirection.incoming,
            party_id=first.party_id,
            pay_date=today - timedelta(days=20),
            amount=first.total,
            method=PaymentMethod.bank_transfer,
            reference="MCB-77120",
            allocations=[AllocationIn(document_id=first.id, amount=first.total)],
        ),
    )
    half = (part.total / 2).quantize(D("1"))
    payments.record(
        db,
        actor,
        PaymentIn(
            direction=PaymentDirection.incoming,
            party_id=part.party_id,
            pay_date=today - timedelta(days=4),
            amount=half,
            method=PaymentMethod.online,
            reference="Raast 0098123",
            allocations=[AllocationIn(document_id=part.id, amount=half)],
        ),
    )

    # Open pipeline: a quotation and a sales order waiting to be invoiced.
    documents.issue_or_post(
        db, actor, draft(DocType.quotation, customers[3], [("RICE-5KG", 40), ("OIL-1L", 48)], today)
    )
    documents.issue_or_post(
        db,
        actor,
        draft(DocType.sales_order, customers[2], [("GHEE-1KG", 30), ("TEA-900G", 5)], today),
    )

    # Two WhatsApp messages, already read by the order agent so suggestions are waiting.
    now = datetime.now(UTC)
    for i, (wa_id, name, body) in enumerate(WHATSAPP):
        msg = wa.ingest(
            db,
            tenant.id,
            wa.Inbound(
                phone_number_id=tenant.whatsapp_phone_number_id or "",
                wa_id=wa_id,
                profile_name=name,
                message_id=f"demo.{tenant.id.hex[:8]}.{i}",
                text=body,
                timestamp=now - timedelta(minutes=30 - 10 * i),
            ),
        )
        if msg is not None:
            agent.process(db, msg.id)
    db.flush()


def purge_expired(db: Session, batch: int = 20) -> int:
    """Delete expired demo businesses. Safe to run from several workers at once."""
    n = int(db.execute(text("SELECT demo_purge_expired(:n)"), {"n": batch}).scalar() or 0)
    db.commit()
    return n
