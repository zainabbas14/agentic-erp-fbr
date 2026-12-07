"""HTTP client for PRAL's DI API, and the classification of its answers."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from app.core.config import get_settings

Outcome = Literal["accepted", "rejected", "retry", "auth", "error"]

# Tests swap this for a client bound to the in-process mock.
_http_factory: Callable[[], httpx.Client] | None = None


def set_http_factory(factory: Callable[[], httpx.Client] | None) -> None:
    global _http_factory
    _http_factory = factory


def _client() -> httpx.Client:
    if _http_factory is not None:
        return _http_factory()
    s = get_settings()
    return httpx.Client(base_url=s.fbr_api_base, timeout=s.fbr_timeout_seconds)


@dataclass(frozen=True)
class Result:
    outcome: Outcome
    endpoint: str
    http_status: int | None
    response: dict[str, Any] | None
    error: str | None
    duration_ms: int
    invoice_number: str | None = None
    dated: str | None = None
    errors: list[dict[str, str]] | None = None


def _errors(vr: dict[str, Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if vr.get("errorCode") or vr.get("error"):
        out.append(
            {
                "item": "",
                "code": str(vr.get("errorCode") or ""),
                "message": str(vr.get("error") or ""),
            }
        )
    for st in vr.get("invoiceStatuses") or []:
        if st.get("statusCode") not in (None, "00"):
            out.append(
                {
                    "item": str(st.get("itemSNo", "")),
                    "code": str(st.get("errorCode") or ""),
                    "message": str(st.get("error") or ""),
                }
            )
    return out


def call(
    kind: Literal["post", "validate"], payload: dict[str, Any], token: str, *, sandbox: bool
) -> Result:
    endpoint = f"{'postinvoicedata' if kind == 'post' else 'validateinvoicedata'}{'_sb' if sandbox else ''}"
    started = time.monotonic()

    def done(outcome: Outcome, **kw: Any) -> Result:
        return Result(
            outcome=outcome,
            endpoint=endpoint,
            duration_ms=int((time.monotonic() - started) * 1000),
            **kw,
        )

    try:
        with _client() as http:
            r = http.post(
                f"/di_data/v1/di/{endpoint}",
                json=payload,
                headers={"Authorization": f"Bearer {token}"},
            )
    except httpx.TimeoutException:
        return done("retry", http_status=None, response=None, error="PRAL didn't answer in time")
    except httpx.HTTPError as e:
        return done(
            "retry",
            http_status=None,
            response=None,
            error=f"Couldn't reach PRAL: {e.__class__.__name__}",
        )

    try:
        body: dict[str, Any] | None = r.json()
    except ValueError:
        body = None
    if r.status_code == 401:
        return done("auth", http_status=401, response=body, error="PRAL refused the token (401)")
    if r.status_code >= 500 or r.status_code == 429:
        return done(
            "retry", http_status=r.status_code, response=body, error=f"PRAL error {r.status_code}"
        )
    if r.status_code != 200 or not isinstance(body, dict) or "validationResponse" not in body:
        return done(
            "error",
            http_status=r.status_code,
            response=body,
            error=f"Unexpected PRAL reply ({r.status_code})",
        )

    vr = body["validationResponse"] or {}
    if vr.get("statusCode") == "00":
        number = body.get("invoiceNumber")
        if kind == "post" and not number:
            return done(
                "retry",
                http_status=200,
                response=body,
                error="Valid, but no FBR invoice number returned",
            )
        return done(
            "accepted",
            http_status=200,
            response=body,
            error=None,
            invoice_number=number,
            dated=body.get("dated"),
        )
    return done(
        "rejected",
        http_status=200,
        response=body,
        error="FBR rejected the invoice",
        errors=_errors(vr),
    )
