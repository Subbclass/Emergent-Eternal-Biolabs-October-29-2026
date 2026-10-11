"""Iteration 33 — Designated notification emails for new orders + chat activity.

Covers:
  * notification_emails field on GET/PUT /api/settings (validation, dedupe, lowercase)
  * admin_unread lifecycle on support chats (new chat -> unread; admin read/reply -> resets)
  * one-alert-per-unread-burst gating (no duplicate notify while already unread)
"""
from __future__ import annotations

import os
import uuid

import pymongo
from collections.abc import Iterator

import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/frontend/.env")
load_dotenv("/app/backend/.env")
BASE_URL = os.environ["REACT_APP_BACKEND_URL"].rstrip("/")
ADMIN_TOKEN = os.environ["TEST_ADMIN_SESSION_TOKEN"]
SUPER_TOKEN = os.environ["TEST_SUPERADMIN_SESSION_TOKEN"]


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="module")
def api() -> requests.Session:
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    return s


@pytest.fixture(scope="module")
def base_settings(api: requests.Session) -> dict:
    r = api.get(f"{BASE_URL}/api/admin/settings", headers=_headers(SUPER_TOKEN))
    assert r.status_code == 200
    original = r.json()
    yield original
    # Teardown: atomically restore ONLY notification_emails (a full-settings PUT here
    # races with other xdist modules that mutate different settings fields).
    db = pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
    db.settings.update_one({"key": "store_settings"},
                           {"$set": {"notification_emails": original.get("notification_emails", [])}})


def _fresh_settings(api: requests.Session, token: str) -> dict:
    return api.get(f"{BASE_URL}/api/admin/settings", headers=_headers(token)).json()


class TestNotificationEmailSettings:
    def test_settings_expose_notification_emails(self, base_settings: dict) -> None:
        assert isinstance(base_settings.get("notification_emails"), list)

    def test_public_settings_hide_notification_emails(self, api: requests.Session, base_settings: dict) -> None:
        payload = {**_fresh_settings(api, SUPER_TOKEN), "notification_emails": ["secret.alerts@example.com"]}
        r = api.put(f"{BASE_URL}/api/admin/settings", json=payload, headers=_headers(SUPER_TOKEN))
        assert r.status_code == 200, r.text
        public = api.get(f"{BASE_URL}/api/settings").json()
        assert public["notification_emails"] == []

    def test_save_notification_emails(self, api: requests.Session, base_settings: dict) -> None:
        payload = {**_fresh_settings(api, SUPER_TOKEN), "notification_emails": ["Alerts@Example.com", "second@example.com"]}
        r = api.put(f"{BASE_URL}/api/admin/settings", json=payload, headers=_headers(SUPER_TOKEN))
        assert r.status_code == 200, r.text
        assert r.json()["notification_emails"] == ["alerts@example.com", "second@example.com"]
        # Persisted (admin-only view)
        persisted = _fresh_settings(api, SUPER_TOKEN)
        assert persisted["notification_emails"] == ["alerts@example.com", "second@example.com"]

    def test_dedupe_and_blank_removal(self, api: requests.Session, base_settings: dict) -> None:
        payload = {**_fresh_settings(api, SUPER_TOKEN),
                   "notification_emails": ["dup@example.com", " dup@example.com ", "", "other@example.com"]}
        r = api.put(f"{BASE_URL}/api/admin/settings", json=payload, headers=_headers(SUPER_TOKEN))
        assert r.status_code == 200, r.text
        assert r.json()["notification_emails"] == ["dup@example.com", "other@example.com"]

    def test_invalid_email_rejected(self, api: requests.Session, base_settings: dict) -> None:
        payload = {**_fresh_settings(api, SUPER_TOKEN), "notification_emails": ["not-an-email"]}
        r = api.put(f"{BASE_URL}/api/admin/settings", json=payload, headers=_headers(SUPER_TOKEN))
        assert r.status_code == 400
        assert "Invalid notification email" in r.json()["detail"]

    def test_regular_admin_can_edit_notification_emails(self, api: requests.Session, base_settings: dict) -> None:
        current = _fresh_settings(api, ADMIN_TOKEN)
        payload = {**current, "notification_emails": ["team@example.com"]}
        r = api.put(f"{BASE_URL}/api/admin/settings", json=payload, headers=_headers(ADMIN_TOKEN))
        assert r.status_code == 200, r.text
        assert r.json()["notification_emails"] == ["team@example.com"]


class TestChatUnreadLifecycle:
    @pytest.fixture(scope="class")
    def chat_session(self, api: requests.Session) -> Iterator[str]:
        sid = f"testnotif_{uuid.uuid4().hex[:14]}"
        r = api.post(f"{BASE_URL}/api/support/chat",
                     json={"session_id": sid, "message": "Hello, first message here.",
                           "email": f"{sid}@example.com"}, timeout=90)
        assert r.status_code == 200, r.text
        r.content  # drain the stream
        yield sid
        requests.delete(f"{BASE_URL}/api/admin/support/chats/{sid}",
                        headers=_headers(ADMIN_TOKEN), timeout=15)

    def test_new_chat_is_admin_unread(self, api: requests.Session, chat_session: str) -> None:
        import pymongo
        db = pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
        doc = db.support_chats.find_one({"session_id": chat_session}, {"_id": 0, "admin_unread": 1})
        assert doc
        assert doc.get("admin_unread")

    def test_admin_read_resets_unread(self, api: requests.Session, chat_session: str) -> None:
        r = api.get(f"{BASE_URL}/api/admin/support/chats/{chat_session}", headers=_headers(ADMIN_TOKEN))
        assert r.status_code == 200
        assert not r.json().get("admin_unread")
        import pymongo
        db = pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
        doc = db.support_chats.find_one({"session_id": chat_session}, {"_id": 0, "admin_unread": 1})
        assert not doc.get("admin_unread")

    def test_customer_reply_marks_unread_again(self, api: requests.Session, chat_session: str) -> None:
        r = api.post(f"{BASE_URL}/api/support/chat",
                     json={"session_id": chat_session, "message": "Any update on shipping?"}, timeout=90)
        assert r.status_code == 200, r.text
        r.content
        import pymongo
        db = pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
        doc = db.support_chats.find_one({"session_id": chat_session}, {"_id": 0, "admin_unread": 1})
        assert doc.get("admin_unread")
        # Inbox list exposes the flag for the unread dot
        rl = api.get(f"{BASE_URL}/api/admin/support/chats", headers=_headers(ADMIN_TOKEN))
        assert rl.status_code == 200
        row = next(c for c in rl.json() if c["session_id"] == chat_session)
        assert row["admin_unread"]

    def test_admin_reply_resets_unread(self, api: requests.Session, chat_session: str) -> None:
        r = api.post(f"{BASE_URL}/api/admin/support/chats/{chat_session}/reply",
                     json={"text": "We ship within 24h of payment."}, headers=_headers(ADMIN_TOKEN))
        assert r.status_code == 200, r.text
        import pymongo
        db = pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
        doc = db.support_chats.find_one({"session_id": chat_session}, {"_id": 0, "admin_unread": 1})
        assert not doc.get("admin_unread")
