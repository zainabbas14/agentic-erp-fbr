"""A local stand-in for PRAL's Digital Invoicing (DI) API.

It follows the request and response format of PRAL's "Technical Specification for DI
API" (v1.12): the same paths, Bearer authentication, `validationResponse` envelope,
status codes "00" (valid) / "01" (invalid) and the spec's error codes for the rules it
implements. It is NOT FBR: it implements a useful subset of FBR's rules so the ERP's
integration (mapping, retries, rejections) can be built and tested without a
registered taxpayer account.

Run:  uvicorn fbr_mock.main:app --port 8090
Valid tokens: anything starting with "mock-" (configurable with MOCK_TOKEN_PREFIX).

Where the spec doesn't say what the invoice-level code is when only items fail, the mock
uses "0400" (mock-specific).

Test hooks (not part of PRAL's API):
  POST /_mock/outage {"count": 3, "status": 503}  next N calls fail with that HTTP status
  GET  /_mock/invoices                              everything accepted so far
  POST /_mock/reset                                 clear state
"""

import os
import re
import time
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

app = FastAPI(title="Mock PRAL DI API", version="1.12-mock")

TOKEN_PREFIX = os.environ.get("MOCK_TOKEN_PREFIX", "mock-")
PROVINCES = {
    "SINDH",
    "PUNJAB",
    "KHYBER PAKHTUNKHWA",
    "BALOCHISTAN",
    "CAPITAL TERRITORY",
    "GILGIT BALTISTAN",
    "AZAD JAMMU AND KASHMIR",
}
SALE_TYPES = {
    "Goods at standard rate (default)",
    "Goods at Reduced Rate",
    "3rd Schedule Goods",
    "Exempt goods",
    "Goods at zero-rate",
}
NTN_CNIC = re.compile(r"^(\d{7}|\d{13})$")

_state: dict[str, Any] = {"outage": {"count": 0, "status": 503}, "invoices": [], "seq": 0}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _dec(v: Any) -> Decimal | None:
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None


def _err(code: str, msg: str) -> dict[str, str]:
    return {"errorCode": code, "error": msg}


def _check_header(inv: dict[str, Any], sandbox: bool) -> dict[str, str] | None:
    if inv.get("invoiceType") not in ("Sale Invoice", "Debit Note"):
        return _err("0003", "Provide proper invoice type.")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(inv.get("invoiceDate", ""))):
        return _err("0005", "Please provide date in valid format (YYYY-MM-DD).")
    seller = str(inv.get("sellerNTNCNIC", ""))
    if not NTN_CNIC.match(seller):
        return _err(
            "0001", "Seller not registered for sales tax, please provide valid registration/NTN."
        )
    for field, code in (("sellerProvince", "0073"), ("buyerProvince", "0074")):
        if str(inv.get(field, "")).upper() not in PROVINCES:
            return _err(code, f"Provide valid {field}.")
    reg = inv.get("buyerRegistrationType")
    if reg not in ("Registered", "Unregistered"):
        return _err("0053", "Provided buyer registration type is invalid.")
    buyer = str(inv.get("buyerNTNCNIC") or "")
    if reg == "Registered" and not NTN_CNIC.match(buyer):
        return _err("0002", "Invalid buyer registration no or NTN.")
    if buyer and buyer == seller:
        return _err("0058", "Self-invoicing not allowed.")
    if not inv.get("buyerBusinessName"):
        return _err("0010", "Provide buyer name.")
    if sandbox and not inv.get("scenarioId"):
        return _err("0011", "Provide scenario ID (sandbox).")
    if not isinstance(inv.get("items"), list) or not inv["items"]:
        return _err("0098", "Provide at least one item.")
    return None


def _check_item(item: dict[str, Any], registered_buyer: bool) -> dict[str, str] | None:
    if not item.get("hsCode") or not re.fullmatch(r"\d{4}\.\d{4}", str(item["hsCode"])):
        return _err("0019", "Please provide HSCode.")
    if item.get("saleType") not in SALE_TYPES:
        return _err("0013", "Provide valid sale type.")
    rate = str(item.get("rate", ""))
    if not rate:
        return _err("0046", "Provide rate.")
    if not item.get("uoM"):
        return _err("0099", "UOM is not valid.")
    fields = (
        "quantity",
        "valueSalesExcludingST",
        "salesTaxApplicable",
        "totalValues",
        "salesTaxWithheldAtSource",
    )
    vals = {f: _dec(item.get(f)) for f in fields}
    if any(v is None for v in vals.values()):
        return _err("0300", "Invalid decimal value provided.")
    if not registered_buyer and vals["salesTaxWithheldAtSource"]:
        return _err("0070", "Sales tax withheld at source is not allowed for unregistered buyers.")
    value, tax = vals["valueSalesExcludingST"], vals["salesTaxApplicable"]
    if value is None or tax is None:  # pragma: no cover - checked above
        return _err("0300", "Invalid decimal value provided.")
    if item["saleType"] == "3rd Schedule Goods":
        retail = _dec(item.get("fixedNotifiedValueOrRetailPrice"))
        if not retail:
            return _err("0090", "Fixed / notified value or retail price is missing.")
        pct = _dec(rate.rstrip("%")) or Decimal(0)
        expected = (retail * pct / (100 + pct)).quantize(Decimal("0.01"), ROUND_HALF_UP)
    elif rate.endswith("%"):
        pct = _dec(rate.rstrip("%")) or Decimal(0)
        expected = (value * pct / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
    else:  # "Exempt"
        expected = Decimal(0)
    if abs(expected - tax) > Decimal("1.00"):
        return _err("0102", f"Calculated sales tax {expected} does not match provided {tax}.")
    return None


def _envelope(
    ok: bool, header_err: dict[str, str] | None, item_results: list[dict[str, Any]]
) -> dict[str, Any]:
    vr: dict[str, Any] = {
        "statusCode": "00" if ok else "01",
        "status": "Valid" if ok else "Invalid",
        "errorCode": None if ok else (header_err or {}).get("errorCode"),
        "error": "" if ok else (header_err or {}).get("error", ""),
        "invoiceStatuses": item_results,
    }
    return {"dated": _now(), "validationResponse": vr}


def _handle(body: dict[str, Any], *, sandbox: bool, post: bool) -> dict[str, Any]:
    header_err = _check_header(body, sandbox)
    items: list[dict[str, Any]] = (
        body.get("items") or [] if isinstance(body.get("items"), list) else []
    )
    registered = body.get("buyerRegistrationType") == "Registered"
    results: list[dict[str, Any]] = []
    for i, item in enumerate(items, start=1):
        e = (
            _check_item(item, registered)
            if isinstance(item, dict)
            else _err("0300", "Invalid item.")
        )
        results.append(
            {
                "itemSNo": str(i),
                "statusCode": "01" if e else "00",
                "status": "Invalid" if e else "Valid",
                "errorCode": e["errorCode"] if e else None,
                "error": e["error"] if e else "",
            }
        )
    ok = header_err is None and all(r["statusCode"] == "00" for r in results)
    if not ok and header_err is None:
        header_err = _err("0400", "One or more items are invalid.")
    out = _envelope(ok, header_err, results)
    if ok and post:
        _state["seq"] += 1
        number = f"{body['sellerNTNCNIC']}DI{int(time.time() * 1000)}{_state['seq']:03d}"
        out = {"invoiceNumber": number, **out}
        for n, r in enumerate(results, start=1):
            r["invoiceNo"] = f"{number}-{n}"
        _state["invoices"].append({"invoiceNumber": number, "invoice": body, "dated": out["dated"]})
    return out


async def _endpoint(
    request: Request, authorization: str | None, *, sandbox: bool, post: bool
) -> JSONResponse:
    outage = _state["outage"]
    if outage["count"] > 0:
        outage["count"] -= 1
        return JSONResponse(
            {"error": "Service temporarily unavailable"}, status_code=outage["status"]
        )
    if (
        not authorization
        or not authorization.startswith("Bearer ")
        or not authorization[7:].startswith(TOKEN_PREFIX)
    ):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "Invalid JSON"}, status_code=500)
    if not isinstance(body, dict):
        return JSONResponse({"error": "Invalid JSON"}, status_code=500)
    return JSONResponse(_handle(body, sandbox=sandbox, post=post))


for _path, _sb, _post in (
    ("/di_data/v1/di/postinvoicedata_sb", True, True),
    ("/di_data/v1/di/postinvoicedata", False, True),
    ("/di_data/v1/di/validateinvoicedata_sb", True, False),
    ("/di_data/v1/di/validateinvoicedata", False, False),
):

    def _make(sb: bool, post: bool):  # type: ignore[no-untyped-def]
        async def handler(
            request: Request, authorization: str | None = Header(default=None)
        ) -> JSONResponse:
            return await _endpoint(request, authorization, sandbox=sb, post=post)

        return handler

    app.post(_path)(_make(_sb, _post))


@app.post("/_mock/outage")
def simulate_outage(body: dict[str, int]) -> dict[str, Any]:
    _state["outage"] = {"count": int(body.get("count", 1)), "status": int(body.get("status", 503))}
    return _state["outage"]  # type: ignore[no-any-return]


@app.get("/_mock/invoices")
def accepted_invoices() -> list[dict[str, Any]]:
    return _state["invoices"]  # type: ignore[no-any-return]


@app.post("/_mock/reset")
def reset() -> dict[str, str]:
    _state.update({"outage": {"count": 0, "status": 503}, "invoices": [], "seq": 0})
    return {"status": "reset"}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "mock-pral"}
