"""Iteration 28 — Second code-review pass verification.

Focuses ONLY on the 4 touched code paths:
  * routes/orders.py:_start_stripe_session helper + payments/checkout guard rail
  * routes/orders.py:list_order_notes projection now includes 'id', uses `if not doc`
    - Must return 200 [] when the order has no admin_notes field (NOT 404).
  * routes/support.py:admin_reply_support_chat projection includes 'session_id' + `if not doc`
    - Reply must succeed even when the conversation doc has no email field.
  * Backend log line "Sent chat reply copy" should only fire for the WITH-email chat.
"""
from __future__ import annotations

import os
import uuid

import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/frontend/.env")
load_dotenv("/app/backend/.env")
BASE = os.environ["REACT_APP_BACKEND_URL"].rstrip("/")
ADMIN = os.environ["TEST_ADMIN_SESSION_TOKEN"]
BUYER = os.environ["TEST_BUYER_SESSION_TOKEN"]
TRACK_ORDER = "test-track-order-001"


def hdr(t):
    return {"Authorization": f"Bearer {t}"}


@pytest.fixture(scope="module")
def api():
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    return s


# ------- (1) Notes GET on order with no notes must return 200 [] --------
class TestListOrderNotesEdgeCase:
    def test_notes_on_track_order_empty_or_list(self, api):
        """SP-TRACK1 doc may not have admin_notes at all — must NOT 404."""
        r = api.get(f"{BASE}/api/admin/orders/{TRACK_ORDER}/notes", headers=hdr(ADMIN))
        assert r.status_code == 200, f"Expected 200, got {r.status_code}: {r.text}"
        assert isinstance(r.json(), list)

    def test_notes_on_bogus_order_404(self, api):
        r = api.get(f"{BASE}/api/admin/orders/does-not-exist-xyz/notes", headers=hdr(ADMIN))
        assert r.status_code == 404

    def test_notes_add_list_delete_and_summary(self, api):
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
    def test_checkout_returns_400_when_card_disabled(self, api):
        r = api.post(f"{BASE}/api/payments/checkout",
                     json={"order_id": TRACK_ORDER,
                           "origin_url": BASE},
                     headers=hdr(BUYER))
        assert r.status_code == 400, r.text
        detail = r.json().get("detail", "")
        assert "unavailable" in detail.lower()


# ------- (3) Admin reply — with-email + without-email conversations -----
class TestAdminReplyNoEmailPath:
    def test_reply_to_missing_session_404(self, api):
        r = api.post(f"{BASE}/api/admin/support/chats/does_not_exist_iter28/reply",
                     json={"text": "hi"}, headers=hdr(ADMIN))
        assert r.status_code == 404
        assert "not found" in r.json().get("detail", "").lower()

    def test_reply_empty_text_400(self, api):
        # Create a seed chat WITH email so 400 can be tested without hitting 404
        sid = f"iter28email_{uuid.uuid4().hex[:10]}"
        rp = api.post(f"{BASE}/api/support/chat",
                      json={"session_id": sid, "message": "iter28 test",
                            "email": "delivered@resend.dev"},
                      stream=True, timeout=45)
        assert rp.status_code == 200
        for _ in rp.iter_content(chunk_size=None):
            pass
        r = api.post(f"{BASE}/api/admin/support/chats/{sid}/reply",
                     json={"text": "   "}, headers=hdr(ADMIN))
        assert r.status_code == 400
        # cleanup
        api.delete(f"{BASE}/api/admin/support/chats/{sid}", headers=hdr(ADMIN))

    def test_reply_success_with_email_and_without_email(self, api):
        """Create two chats:
          1) sid_with_email — expect 200 reply + 'Sent chat reply copy' log
          2) sid_without_email — expect 200 reply, NO copy log line
        Then clean both up.
        """
        sid_email = f"iter28email_{uuid.uuid4().hex[:10]}"
        sid_noemail = f"iter28noemail_{uuid.uuid4().hex[:10]}"

        # Seed both
        r1 = api.post(f"{BASE}/api/support/chat",
                      json={"session_id": sid_email,
                            "message": "iter28 with email",
                            "email": "delivered@resend.dev"},
                      stream=True, timeout=60)
        assert r1.status_code == 200
        for _ in r1.iter_content(chunk_size=None):
            pass

        r2 = api.post(f"{BASE}/api/support/chat",
                      json={"session_id": sid_noemail,
                            "message": "iter28 without email"},
                      stream=True, timeout=60)
        assert r2.status_code == 200
        for _ in r2.iter_content(chunk_size=None):
            pass

        # Admin replies — both must succeed with 200
        text_e = f"TEST_iter28 with-email reply {uuid.uuid4().hex[:6]}"
        rr1 = api.post(f"{BASE}/api/admin/support/chats/{sid_email}/reply",
                       json={"text": text_e}, headers=hdr(ADMIN))
        assert rr1.status_code == 200
        assert rr1.json()["role"] == "admin"
        assert rr1.json()["text"] == text_e

        text_n = f"TEST_iter28 no-email reply {uuid.uuid4().hex[:6]}"
        rr2 = api.post(f"{BASE}/api/admin/support/chats/{sid_noemail}/reply",
                       json={"text": text_n}, headers=hdr(ADMIN))
        assert rr2.status_code == 200, rr2.text
        assert rr2.json()["role"] == "admin"
        assert rr2.json()["text"] == text_n

        # Verify email presence via admin GET
        g1 = api.get(f"{BASE}/api/admin/support/chats/{sid_email}", headers=hdr(ADMIN))
        assert g1.status_code == 200
        assert g1.json().get("email") == "delivered@resend.dev"

        g2 = api.get(f"{BASE}/api/admin/support/chats/{sid_noemail}", headers=hdr(ADMIN))
        assert g2.status_code == 200
        assert not g2.json().get("email")

        # Cleanup
        api.delete(f"{BASE}/api/admin/support/chats/{sid_email}", headers=hdr(ADMIN))
        api.delete(f"{BASE}/api/admin/support/chats/{sid_noemail}", headers=hdr(ADMIN))

        # Expose sids for the log-verification step
        TestAdminReplyNoEmailPath.sid_email = sid_email
        TestAdminReplyNoEmailPath.sid_noemail = sid_noemail
