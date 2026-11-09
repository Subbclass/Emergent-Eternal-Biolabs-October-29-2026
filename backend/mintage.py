"""Mintage Pay — debit card and crypto checkout (replaces the old Stripe card path).

Server side only: the store key never reaches the browser. Orders are marked paid only after the invoice is re-read
from Mintage (signed webhook or status poll), never from the browser.
API reference: https://mintagepay.com/docs/api/ · webhooks: https://mintagepay.com/docs/webhooks/
"""
import os
import hmac
import time
import hashlib
from typing import Optional
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

import httpx

MINTAGE_BASE = (os.environ.get("MINTAGE_BASE") or "https://app.mintagepay.com").strip().rstrip("/")
MINTAGE_API_KEY = os.environ.get("MINTAGE_API_KEY", "").strip()
MINTAGE_WEBHOOK_SECRET = os.environ.get("MINTAGE_WEBHOOK_SECRET", "").strip()

METHODS = ("card", "crypto")            # order.payment_method values paid through Mintage
OPEN_STATUSES = ("open", "partially_paid")
INVOICE_EXPIRY_MINUTES = 1440           # same as the live Mintage stores
SIGNATURE_TOLERANCE_SECONDS = 300


class MintageError(Exception):
    pass


def configured() -> bool:
    return bool(MINTAGE_API_KEY)


def _headers(idempotency_key: Optional[str] = None) -> dict:
    if not MINTAGE_API_KEY:
        raise MintageError("MINTAGE_API_KEY is not set")
    headers = {"Authorization": f"Bearer {MINTAGE_API_KEY}", "Accept": "application/json"}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    return headers


async def create_invoice(order: dict, idempotency_key: str, return_url: str, cancel_url: str) -> dict:
    """One invoice per payment attempt. Priced in CAD; the buyer pays the USD equivalent."""
    body = {
        "amount": f"{float(order['total']):.2f}",
        "currency": "CAD",
        "order_id": order["order_number"],
        "description": f"Order {order['order_number']}",
        "redirect_url": return_url,   # its origin is the one site allowed to frame the payment pop-up
        "cancel_url": cancel_url,
        "metadata": {"order_id": order["id"]},
        "expires_in_minutes": INVOICE_EXPIRY_MINUTES,
        "send_receipt": False,        # the store sends its own "payment received" email
    }
    if order.get("email"):            # Mintage refuses nulls, so the key is only sent when there is an address
        body["buyer_email"] = order["email"]
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post(f"{MINTAGE_BASE}/v1/invoices", json=body, headers=_headers(idempotency_key))
    if r.status_code not in (200, 201):
        raise MintageError(f"create invoice failed: HTTP {r.status_code} {r.text[:300]}")
    return r.json()


async def get_invoice(invoice_id: str) -> dict:
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.get(f"{MINTAGE_BASE}/v1/invoices/{invoice_id}", headers=_headers())
    if r.status_code != 200:
        raise MintageError(f"get invoice {invoice_id} failed: HTTP {r.status_code} {r.text[:300]}")
    return r.json()


def is_paid(invoice: dict) -> bool:
    """Paid in full (or within tolerance) and not held for a sanctions review."""
    return invoice.get("status") == "paid" and not invoice.get("held_for_review")


def rail_url(checkout_url: str, method: str) -> str:
    """The payment page opened straight on the buyer's choice (same rules as the Mintage Pay plugin 1.20.0):
    card -> <checkout_url>/card?method=card · crypto -> <checkout_url>?pay=crypto."""
    parts = urlsplit(checkout_url)
    if not parts.scheme or not parts.netloc:
        return checkout_url
    path = parts.path
    query = dict(parse_qsl(parts.query))
    if method == "card":
        path = path.rstrip("/") + "/card"
        query["method"] = "card"
    elif method == "crypto":
        query["pay"] = "crypto"
    else:
        return checkout_url
    return urlunsplit((parts.scheme, parts.netloc, path, urlencode(query), parts.fragment))


def _parse_signature_header(header: str) -> tuple[str, list[str]]:
    """'t=<unix seconds>,v1=<hex>[,v1=<hex>...]' -> (t, [v1, ...]); unknown keys are ignored."""
    t, sigs = "", []
    for part in header.split(","):
        key, _, value = part.strip().partition("=")
        if key == "t":
            t = value
        elif key == "v1":
            sigs.append(value)
    return t, sigs


def _is_fresh(t: str, now: Optional[float]) -> bool:
    current = now if isinstance(now, (int, float)) else time.time()
    return abs(current - int(t)) <= SIGNATURE_TOLERANCE_SECONDS


def verify_signature(header: str, raw_body: bytes, now: Optional[float] = None) -> bool:
    """MintagePay-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256 of "<t>.<raw body>">, at most 5 minutes old."""
    if not MINTAGE_WEBHOOK_SECRET or not header:
        return False
    t, sigs = _parse_signature_header(header)
    if not t.isdigit() or not sigs or not _is_fresh(t, now):
        return False
    expected = hmac.new(MINTAGE_WEBHOOK_SECRET.encode(), f"{t}.".encode() + raw_body, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, s) for s in sigs)
