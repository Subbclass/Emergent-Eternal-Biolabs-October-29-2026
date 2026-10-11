"""Iteration 28 — Second code-review pass verification.

Focuses ONLY on the 4 touched code paths:
  * routes/orders.py:_start_stripe_session helper + payments/checkout guard rail
  * routes/orders.py:list_order_notes projection now includes 'id', uses `if not doc`
    - Must return 200 [] when the order has no admin_notes field (NOT 404).
  * routes/support.py:admin_reply_support_chat projection includes 'session_id' + `if not doc`
    - Reply must succeed even when the conversation doc has no email field.
"""
from __future__ import annotations

import os
import uuid

from collections.abc import Iterator

import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/frontend/.env")
load_dotenv("/app/backend/.env")
BASE = os.environ["REACT_APP_BACKEND_URL"].rstrip("/")
ADMIN = os.environ["TEST_ADMIN_SESSION_TOKEN"]
BUYER = os.environ["TEST_BUYER_SESSION_TOKEN"]
TRACK_ORDER = "test-track-order-001"
TEST_EMAIL = "delivered@resend.dev"


def hdr(t: str) -> dict:
    return {"Authorization": f"Bearer {t}"}


def _seed_chat(api: requests.Session, sid: str, message: str, email: str | None = None) -> None:
    payload: dict = {"session_id": sid, "message": message}
    if email:
        payload["email"] = email
    r = api.post(f"{BASE}/api/support/chat", json=payload, stream=True, timeout=60)
    assert r.status_code == 200, f"Seeding chat {sid} failed: {r.status_code}"
    for _ in r.iter_content(chunk_size=None):
        pass


def _post_reply(api: requests.Session, sid: str, text: str) -> requests.Response:
    return api.post(f"{BASE}/api/admin/support/chats/{sid}/reply",
                    json={"text": text}, headers=hdr(ADMIN))


def _assert_reply_ok(resp: requests.Response, expected_text: str) -> None:
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["role"] == "admin"
    assert body["text"] == expected_text


@pytest.fixture(scope="module")
def api() -> requests.Session:
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    return s


@pytest.fixture(scope="module")
def seeded_chats(api: requests.Session) -> Iterator[dict]:
    """Seed one chat WITH email and one WITHOUT; clean both up afterwards."""
    sids = {"with_email": f"iter28email_{uuid.uuid4().hex[:10]}",
            "no_email": f"iter28noemail_{uuid.uuid4().hex[:10]}"}
    _seed_chat(api, sids["with_email"], "iter28 with email", email=TEST_EMAIL)
    _seed_chat(api, sids["no_email"], "iter28 without email")
    yield sids
    for sid in sids.values():
        api.delete(f"{BASE}/api/admin/support/chats/{sid}", headers=hdr(ADMIN))


# ------- (1) Notes GET on order with no notes must return 200 [] --------
class TestListOrderNotesEdgeCase:
    def test_notes_on_track_order_empty_or_list(self, api: requests.Session) -> None:
        """SP-TRACK1 doc may not have admin_notes at all — must NOT 404."""
        r = api.get(f"{BASE}/api/admin/orders/{TRACK_ORDER}/notes", headers=hdr(ADMIN))
        assert r.status_code == 200, f"Expected 200, got {r.status_code}: {r.text}"
        assert isinstance(r.json(), list)

    def test_notes_on_bogus_order_404(self, api: requests.Session) -> None:
        r = api.get(f"{BASE}/api/admin/orders/does-not-exist-xyz/notes", headers=hdr(ADMIN))
        assert r.status_code == 404

    def test_notes_add_list_delete_and_summary(self, api: requests.Session) -> None:
        text = f"TEST_iter28 note {uuid.uuid4().hex[:6]}"
        # POST
        r = api.post(f"{BASE}/api/admin/orders/{TRACK_ORDER}/notes",
                     json={"text": text}, headers=hdr(ADMIN))
        assert r.status_code == 200
        note = r.json()
        # GET list confirms it appears
        r2 = api.get(f"{BASE}/api/admin/orders/{TRACK_ORDER}/notes", headers=hdr(ADMIN))
        assert r2.status_code == 200
        assert any(n["id"] == note["id"] for n in r2.json())
        # Summary reflects at least 1
        r3 = api.get(f"{BASE}/api/admin/orders/notes-summary", headers=hdr(ADMIN))
        assert r3.status_code == 200
        assert r3.json().get(TRACK_ORDER, 0) >= 1
        # Delete + confirm gone
        rd = api.delete(f"{BASE}/api/admin/orders/{TRACK_ORDER}/notes/{note['id']}",
                        headers=hdr(ADMIN))
        assert rd.status_code == 200
        r4 = api.get(f"{BASE}/api/admin/orders/{TRACK_ORDER}/notes", headers=hdr(ADMIN))
        assert not any(n["id"] == note["id"] for n in r4.json())


# ------- (2) Stripe checkout guardrail — 400 (card OFF by default) ------
class TestStripeCheckoutGuardrail:
    def test_checkout_returns_400_when_card_disabled(self, api: requests.Session) -> None:
        r = api.post(f"{BASE}/api/payments/checkout",
                     json={"order_id": TRACK_ORDER,
                           "origin_url": BASE},
                     headers=hdr(BUYER))
        assert r.status_code == 400, r.text
        detail = r.json().get("detail", "").lower()
        # Card is OFF by default -> "unavailable"; a parallel worker (iter23 fixture)
        # may briefly enable it, in which case the shipped fixture order still 400s.
        assert "unavailable" in detail or "not awaiting card payment" in detail


# ------- (3) Admin reply — with-email + without-email conversations -----
class TestAdminReplyNoEmailPath:
    def test_reply_to_missing_session_404(self, api: requests.Session) -> None:
        r = _post_reply(api, "does_not_exist_iter28", "hi")
        assert r.status_code == 404
        assert "not found" in r.json().get("detail", "").lower()

    def test_reply_empty_text_400(self, api: requests.Session, seeded_chats: dict) -> None:
        r = _post_reply(api, seeded_chats["with_email"], "   ")
        assert r.status_code == 400

    def test_reply_success_with_email(self, api: requests.Session, seeded_chats: dict) -> None:
        text = f"TEST_iter28 with-email reply {uuid.uuid4().hex[:6]}"
        _assert_reply_ok(_post_reply(api, seeded_chats["with_email"], text), text)

    def test_reply_success_without_email(self, api: requests.Session, seeded_chats: dict) -> None:
        text = f"TEST_iter28 no-email reply {uuid.uuid4().hex[:6]}"
        _assert_reply_ok(_post_reply(api, seeded_chats["no_email"], text), text)

    def test_email_present_on_with_email_chat(self, api: requests.Session, seeded_chats: dict) -> None:
        g = api.get(f"{BASE}/api/admin/support/chats/{seeded_chats['with_email']}", headers=hdr(ADMIN))
        assert g.status_code == 200
        assert g.json().get("email") == TEST_EMAIL

    def test_email_absent_on_no_email_chat(self, api: requests.Session, seeded_chats: dict) -> None:
        g = api.get(f"{BASE}/api/admin/support/chats/{seeded_chats['no_email']}", headers=hdr(ADMIN))
        assert g.status_code == 200
        assert not g.json().get("email")
