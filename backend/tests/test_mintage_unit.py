"""Mintage Pay helpers: payment-page URLs, webhook signatures, paid rule. Pure unit tests (no network, no DB)."""
import hashlib
import hmac
import importlib
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["MINTAGE_WEBHOOK_SECRET"] = "whsec_unit"
import mintage  # noqa: E402

importlib.reload(mintage)

CHECKOUT = "https://pay.mintagepay.com/i/Kp3abc"


def _sign(body: bytes, t: int, secret: str = "whsec_unit") -> str:
    return f"t={t},v1=" + hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()


def test_card_url_opens_the_card_form() -> None:
    assert mintage.rail_url(CHECKOUT, "card") == f"{CHECKOUT}/card?method=card"


def test_crypto_url_opens_the_network_list() -> None:
    assert mintage.rail_url(CHECKOUT, "crypto") == f"{CHECKOUT}?pay=crypto"


def test_other_methods_keep_the_plain_url() -> None:
    assert mintage.rail_url(CHECKOUT, "etransfer") == CHECKOUT


def test_valid_signature_passes() -> None:
    body = b'{"type":"invoice.paid"}'
    assert mintage.verify_signature(_sign(body, 1_000_000), body, now=1_000_100)


def test_wrong_secret_fails() -> None:
    body = b'{"type":"invoice.paid"}'
    assert not mintage.verify_signature(_sign(body, 1_000_000, "whsec_other"), body, now=1_000_000)


def test_tampered_body_fails() -> None:
    assert not mintage.verify_signature(_sign(b'{"a":1}', 1_000_000), b'{"a":2}', now=1_000_000)


def test_old_signature_fails() -> None:
    body = b"{}"
    assert not mintage.verify_signature(_sign(body, 1_000_000), body, now=1_000_000 + 301)


def test_missing_header_fails() -> None:
    assert not mintage.verify_signature("", b"{}")


def test_paid_only_when_paid_and_not_held() -> None:
    assert mintage.is_paid({"status": "paid", "held_for_review": False})
    assert not mintage.is_paid({"status": "paid", "held_for_review": True})
    assert not mintage.is_paid({"status": "open"})
    assert not mintage.is_paid({"status": "expired"})
