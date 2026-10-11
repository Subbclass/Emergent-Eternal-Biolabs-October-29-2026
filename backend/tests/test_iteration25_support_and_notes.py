"""Iteration 25 — Support chatbot + Admin Inbox + Order Notes.

Covers:
  * POST /api/support/chat (streaming, anonymous, email capture)
  * GET /api/support/chat/{session_id} (session restore)
  * GET/PUT/DELETE /api/admin/support/chats (inbox list/detail/status/delete)
  * POST/GET/DELETE /api/admin/orders/{id}/notes and notes-summary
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
ORDER_ID = "test-track-order-001"


def _admin_headers() -> dict:
    return {"Authorization": f"Bearer {ADMIN_TOKEN}"}


@pytest.fixture(scope="module")
def api() -> requests.Session:
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    return s


@pytest.fixture(scope="module")
def anon_session_id() -> str:
    # Unique per-run so we don't collide with prior tests/rate-limit.
    # Self-seeds the conversation so this module's classes work on any xdist worker.
    sid = f"testcs_{uuid.uuid4().hex[:16]}"
    try:
        requests.post(f"{BASE_URL}/api/support/chat",
                      json={"session_id": sid, "message": "Hi, do you ship across Canada?",
                            "email": f"{sid}@example.com"},
                      timeout=90)
    except Exception:
        pass
    yield sid
    # Teardown: remove this worker's conversation (404 if a test already deleted it — fine)
    try:
        requests.delete(f"{BASE_URL}/api/admin/support/chats/{sid}",
                        headers=_admin_headers(), timeout=15)
    except Exception:
        pass


# ---------------------- Support chat (public) ----------------------
class TestSupportChatPublic:
    def test_chat_missing_fields_400(self, api: requests.Session) -> None:
        r = api.post(f"{BASE_URL}/api/support/chat",
                     json={"session_id": "", "message": ""})
        assert r.status_code == 400

    def test_chat_stream_reply_and_persist(self, api: requests.Session, anon_session_id: str) -> None:
        payload = {"session_id": anon_session_id,
                   "message": "Do you offer free shipping?",
                   "email": f"{anon_session_id}@example.com"}
        r = api.post(f"{BASE_URL}/api/support/chat", json=payload,
                     stream=True, timeout=45)
        assert r.status_code == 200, r.text
        # Consume streaming reply
        chunks = []
        for c in r.iter_content(chunk_size=None, decode_unicode=True):
            if c:
                chunks.append(c)
        reply = "".join(chunks)
        assert len(reply) > 20, f"Empty/short LLM reply: {reply!r}"
        # Store fixture data
        pytest.chat_reply = reply
        pytest.chat_email = payload["email"]

    def test_chat_session_restore(self, api: requests.Session, anon_session_id: str) -> None:
        r = api.get(f"{BASE_URL}/api/support/chat/{anon_session_id}")
        assert r.status_code == 200
        data = r.json()
        assert "messages" in data
        msgs = data["messages"]
        # Should have at least user+assistant persisted
        assert len(msgs) >= 2, f"Expected >=2 msgs, got {len(msgs)}: {msgs}"
        roles = [m["role"] for m in msgs]
        assert "user" in roles and "assistant" in roles
        # Email captured (fixture seeds the conversation with this deterministic email)
        assert data.get("email") == f"{anon_session_id}@example.com"

    def test_chat_missing_session_returns_empty(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/support/chat/never_existed_{uuid.uuid4().hex[:8]}")
        assert r.status_code == 200
        assert r.json() == {"messages": [], "email": None}


# ---------------------- Admin inbox ----------------------
class TestAdminInbox:
    def test_list_requires_admin(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/admin/support/chats")
        # 401 or 403 acceptable
        assert r.status_code in (401, 403)

    def test_list_contains_our_session(self, api: requests.Session, anon_session_id: str) -> None:
        r = api.get(f"{BASE_URL}/api/admin/support/chats",
                    headers=_admin_headers())
        assert r.status_code == 200
        rows = r.json()
        assert isinstance(rows, list)
        ids = [row["session_id"] for row in rows]
        assert anon_session_id in ids
        row = next(r for r in rows if r["session_id"] == anon_session_id)
        assert row["status"] == "open"
        assert row["message_count"] >= 2
        assert row["email"] == f"{anon_session_id}@example.com"
        assert row["last_message"]

    def test_get_full_transcript(self, api: requests.Session, anon_session_id: str) -> None:
        r = api.get(f"{BASE_URL}/api/admin/support/chats/{anon_session_id}",
                    headers=_admin_headers())
        assert r.status_code == 200
        d = r.json()
        assert d["session_id"] == anon_session_id
        assert len(d["messages"]) >= 2

    def test_filter_open_vs_resolved(self, api: requests.Session, anon_session_id: str) -> None:
        r_open = api.get(f"{BASE_URL}/api/admin/support/chats?status=open",
                         headers=_admin_headers())
        assert r_open.status_code == 200
        assert anon_session_id in [row["session_id"] for row in r_open.json()]

        r_res = api.get(f"{BASE_URL}/api/admin/support/chats?status=resolved",
                        headers=_admin_headers())
        assert r_res.status_code == 200
        assert anon_session_id not in [row["session_id"] for row in r_res.json()]

    def test_resolve_and_reopen(self, api: requests.Session, anon_session_id: str) -> None:
        r = api.put(f"{BASE_URL}/api/admin/support/chats/{anon_session_id}/status",
                    json={"status": "resolved"}, headers=_admin_headers())
        assert r.status_code == 200
        assert r.json()["status"] == "resolved"

        # Verify in filter
        r_res = api.get(f"{BASE_URL}/api/admin/support/chats?status=resolved",
                        headers=_admin_headers())
        assert anon_session_id in [row["session_id"] for row in r_res.json()]

        # Reopen
        r = api.put(f"{BASE_URL}/api/admin/support/chats/{anon_session_id}/status",
                    json={"status": "open"}, headers=_admin_headers())
        assert r.status_code == 200
        assert r.json()["status"] == "open"

    def test_invalid_status_400(self, api: requests.Session, anon_session_id: str) -> None:
        r = api.put(f"{BASE_URL}/api/admin/support/chats/{anon_session_id}/status",
                    json={"status": "unknown"}, headers=_admin_headers())
        assert r.status_code == 400

    def test_delete_conversation(self, api: requests.Session, anon_session_id: str) -> None:
        r = api.delete(f"{BASE_URL}/api/admin/support/chats/{anon_session_id}",
                       headers=_admin_headers())
        assert r.status_code == 200
        assert r.json().get("deleted")

        # Confirm gone
        r2 = api.get(f"{BASE_URL}/api/admin/support/chats/{anon_session_id}",
                     headers=_admin_headers())
        assert r2.status_code == 404


# ---------------------- Order notes ----------------------
class TestOrderNotes:
    def test_list_requires_admin(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/admin/orders/{ORDER_ID}/notes")
        assert r.status_code in (401, 403)

    def test_add_note_empty_400(self, api: requests.Session) -> None:
        r = api.post(f"{BASE_URL}/api/admin/orders/{ORDER_ID}/notes",
                     json={"text": "   "}, headers=_admin_headers())
        assert r.status_code == 400

    def test_add_note_bad_order_404(self, api: requests.Session) -> None:
        r = api.post(f"{BASE_URL}/api/admin/orders/does-not-exist/notes",
                     json={"text": "hello"}, headers=_admin_headers())
        assert r.status_code == 404

    def test_add_list_delete_note_and_summary(self, api: requests.Session) -> None:
        note = self._add_note(api)
        self._assert_note_listed(api, note)
        self._assert_summary_counts(api)
        self._delete_note_and_verify(api, note["id"])

    def _add_note(self, api: requests.Session) -> dict:
        text = f"TEST_iter25 note {uuid.uuid4().hex[:6]}"
        r = api.post(f"{BASE_URL}/api/admin/orders/{ORDER_ID}/notes",
                     json={"text": text}, headers=_admin_headers())
        assert r.status_code == 200, r.text
        note = r.json()
        assert note["text"] == text
        assert note["admin_email"]
        assert "id" in note and "created_at" in note
        return note

    def _assert_note_listed(self, api: requests.Session, note: dict) -> None:
        r = api.get(f"{BASE_URL}/api/admin/orders/{ORDER_ID}/notes",
                    headers=_admin_headers())
        assert r.status_code == 200
        assert any(n["id"] == note["id"] and n["text"] == note["text"] for n in r.json())

    def _assert_summary_counts(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/admin/orders/notes-summary",
                    headers=_admin_headers())
        assert r.status_code == 200
        summary = r.json()
        assert isinstance(summary, dict)
        assert summary.get(ORDER_ID, 0) >= 1

    def _delete_note_and_verify(self, api: requests.Session, note_id: str) -> None:
        r = api.delete(f"{BASE_URL}/api/admin/orders/{ORDER_ID}/notes/{note_id}",
                       headers=_admin_headers())
        assert r.status_code == 200
        assert r.json().get("deleted")
        r = api.get(f"{BASE_URL}/api/admin/orders/{ORDER_ID}/notes",
                    headers=_admin_headers())
        assert r.status_code == 200
        assert not any(n["id"] == note_id for n in r.json())

    def test_delete_missing_note_404(self, api: requests.Session) -> None:
        r = api.delete(f"{BASE_URL}/api/admin/orders/{ORDER_ID}/notes/{uuid.uuid4()}",
                       headers=_admin_headers())
        assert r.status_code == 404
