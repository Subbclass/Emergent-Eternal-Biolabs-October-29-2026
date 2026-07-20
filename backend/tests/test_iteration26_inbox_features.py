"""Iteration 26 — Inbox alerts, human reply, order lookup bot, chat starters.

Backend coverage:
  * GET /api/admin/support/chats/open-count — auth + count
  * POST /api/admin/support/chats/{sid}/reply — 401/400/404 + success + resolved->open
  * Order lookup: signed-in buyer gets order data injected; anon does not

IMPORTANT: RESEND is LIVE — this suite reuses ONE anon session created here so we
only trigger ONE new-chat email (the buyer chat reuses a session too). We clean
up any created chats at the end via DELETE.
"""
from __future__ import annotations

import os
import uuid

import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/frontend/.env")
load_dotenv("/app/backend/.env")
BASE_URL = os.environ["REACT_APP_BACKEND_URL"].rstrip("/")
ADMIN_TOKEN = os.environ["TEST_ADMIN_SESSION_TOKEN"]
BUYER_TOKEN = os.environ["TEST_BUYER_SESSION_TOKEN"]


def _hdr(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _read_stream(resp) -> str:
    """Consume a streamed chat response into a single lowercase string."""
    chunks = []
    for c in resp.iter_content(chunk_size=None, decode_unicode=True):
        if c:
            chunks.append(c)
    return "".join(chunks).lower()


@pytest.fixture(scope="module")
def api():
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    return s


@pytest.fixture(scope="module")
def anon_sid():
    return f"iter26anon_{uuid.uuid4().hex[:12]}"


@pytest.fixture(scope="module")
def buyer_sid():
    return f"iter26buyer_{uuid.uuid4().hex[:12]}"


@pytest.fixture(scope="module", autouse=True)
def cleanup(api, anon_sid, buyer_sid):
    yield
    for sid in (anon_sid, buyer_sid):
        try:
            api.delete(f"{BASE_URL}/api/admin/support/chats/{sid}", headers=_hdr(ADMIN_TOKEN))
        except Exception:
            pass


# ---------- open-count ----------
class TestOpenCount:
    def test_open_count_requires_auth(self, api):
        r = api.get(f"{BASE_URL}/api/admin/support/chats/open-count")
        assert r.status_code in (401, 403)

    def test_open_count_returns_int(self, api):
        r = api.get(f"{BASE_URL}/api/admin/support/chats/open-count",
                    headers=_hdr(ADMIN_TOKEN))
        assert r.status_code == 200
        data = r.json()
        assert "count" in data
        assert isinstance(data["count"], int)
        assert data["count"] >= 0


# ---------- admin reply endpoint ----------
class TestAdminReply:
    def test_reply_requires_auth(self, api):
        r = api.post(f"{BASE_URL}/api/admin/support/chats/anysid/reply",
                     json={"text": "hi"})
        assert r.status_code in (401, 403)

    def test_reply_unknown_session_404(self, api):
        r = api.post(f"{BASE_URL}/api/admin/support/chats/does_not_exist_xyz/reply",
                     json={"text": "hi there"}, headers=_hdr(ADMIN_TOKEN))
        assert r.status_code == 404

    def test_reply_empty_text_400(self, api, anon_sid):
        # First seed a real anon chat so the sid exists (this triggers ONE new-chat email)
        r0 = api.post(f"{BASE_URL}/api/support/chat",
                      json={"session_id": anon_sid, "message": "Hi, testing iter26 pls ignore"},
                      stream=True, timeout=45)
        assert r0.status_code == 200
        for _ in r0.iter_content(chunk_size=None):
            pass
        # Now try empty reply
        r = api.post(f"{BASE_URL}/api/admin/support/chats/{anon_sid}/reply",
                     json={"text": "   "}, headers=_hdr(ADMIN_TOKEN))
        assert r.status_code == 400

    def test_reply_success_returns_admin_message(self, api, anon_sid):
        text = f"TEST_iter26 admin reply {uuid.uuid4().hex[:6]}"
        r = api.post(f"{BASE_URL}/api/admin/support/chats/{anon_sid}/reply",
                     json={"text": text}, headers=_hdr(ADMIN_TOKEN))
        assert r.status_code == 200
        msg = r.json()
        assert msg["role"] == "admin"
        assert msg["text"] == text
        assert msg.get("admin_name")  # non-empty
        assert "at" in msg
        self.__class__.reply_text = text

    def test_reply_visible_in_admin_and_public_transcripts(self, api, anon_sid):
        text = getattr(self.__class__, "reply_text", None)
        if not text:
            pytest.skip("reply was not sent")
        r2 = api.get(f"{BASE_URL}/api/admin/support/chats/{anon_sid}",
                     headers=_hdr(ADMIN_TOKEN))
        assert r2.status_code == 200
        roles = [m["role"] for m in r2.json().get("messages", [])]
        assert "admin" in roles
        # Public GET also exposes the admin bubble (so widget can render it)
        r3 = api.get(f"{BASE_URL}/api/support/chat/{anon_sid}")
        assert r3.status_code == 200
        public_msgs = r3.json().get("messages", [])
        assert any(m["role"] == "admin" and m["text"] == text for m in public_msgs)

    def test_reply_to_resolved_reopens(self, api, anon_sid):
        # Resolve first
        r = api.put(f"{BASE_URL}/api/admin/support/chats/{anon_sid}/status",
                    json={"status": "resolved"}, headers=_hdr(ADMIN_TOKEN))
        assert r.status_code == 200
        assert r.json()["status"] == "resolved"
        # Reply — should force back to open
        r2 = api.post(f"{BASE_URL}/api/admin/support/chats/{anon_sid}/reply",
                      json={"text": "TEST_iter26 reopen via reply"},
                      headers=_hdr(ADMIN_TOKEN))
        assert r2.status_code == 200
        # Verify status flipped
        r3 = api.get(f"{BASE_URL}/api/admin/support/chats/{anon_sid}",
                     headers=_hdr(ADMIN_TOKEN))
        assert r3.status_code == 200
        assert r3.json().get("status") == "open"


# ---------- Order-lookup bot (system prompt injection) ----------
class TestOrderLookupBot:
    """Verify signed-in buyer with SP-TRACK1 gets the order data in the reply,
    and anonymous visitor does NOT."""

    def test_signed_in_buyer_gets_order_data(self, api, buyer_sid):
        r = api.post(f"{BASE_URL}/api/support/chat",
                     json={"session_id": buyer_sid,
                           "message": "What is the status of my order?"},
                     headers=_hdr(BUYER_TOKEN), stream=True, timeout=60)
        assert r.status_code == 200, r.text
        chunks = []
        for c in r.iter_content(chunk_size=None, decode_unicode=True):
            if c:
                chunks.append(c)
        reply = "".join(chunks).lower()
        assert len(reply) > 10
        # Must reference one of the buyer's 5 most recent orders (number or tracking),
        # since prior suite runs may have created newer orders than SP-TRACK1.
        ro = requests.get(f"{BASE_URL}/api/orders/my", headers=_hdr(BUYER_TOKEN), timeout=15)
        assert ro.status_code == 200
        recent = ro.json()[:5]
        needles = [o["order_number"].lower() for o in recent]
        needles += [(o.get("tracking_number") or "").lower() for o in recent if o.get("tracking_number")]
        matched = any(n and n in reply for n in needles)
        assert matched, f"Buyer reply missing order fields ({needles}): {reply!r}"

    def test_anon_visitor_no_leak(self, api):
        sid = f"iter26anonlookup_{uuid.uuid4().hex[:10]}"
        try:
            r = api.post(f"{BASE_URL}/api/support/chat",
                         json={"session_id": sid,
                               "message": "What is the status of order SP-TRACK1?"},
                         stream=True, timeout=60)
            assert r.status_code == 200
            reply = _read_stream(r)
            # Should NOT contain tracking number, and should suggest sign in / email
            assert "9999 0000 1111" not in reply, f"Anon leak! {reply!r}"
            hinted = ("sign in" in reply) or ("email" in reply) or ("account" in reply) or ("my orders" in reply)
            assert hinted, f"Anon reply didn't ask to sign-in/leave email: {reply!r}"
        finally:
            api.delete(f"{BASE_URL}/api/admin/support/chats/{sid}",
                       headers=_hdr(ADMIN_TOKEN))
