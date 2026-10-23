"""Iteration 60 — email delivery health (root cause of "emails aren't being sent": Resend rejected the old key).
   * POST /admin/email/test — admin-only diagnostic send; 424 (not 5xx, which Cloudflare would mask) with the Resend
     reason on failure; 200 {ok, id} when delivered.
   * The failure hint names a revoked key explicitly so the next outage is obvious in the logs.
"""
from __future__ import annotations

import os
import re
import sys
from collections.abc import Iterator

import pymongo
import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/backend/.env")
sys.path.insert(0, "/app/backend")

with open("/app/frontend/.env") as fh:
    _m = re.search(r"REACT_APP_BACKEND_URL=(\S+)", fh.read())
API = f"{_m.group(1).rstrip('/')}/api"
ADMIN_H = {"Authorization": "Bearer admin_test_session_token_001"}
BUYER_H = {"Authorization": "Bearer buyer_test_session_token_001"}
RESEND_SINK = "delivered@resend.dev"


@pytest.fixture(scope="module")
def db() -> pymongo.database.Database:
    return pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]


@pytest.fixture
def admin_with_deliverable_email(db: pymongo.database.Database) -> Iterator[str]:
    """Resend refuses example.com recipients, so point the test admin at Resend's sink address for one test."""
    doc = db.users.find_one({"user_id": "test-admin-001"}, {"email": 1})
    original = doc["email"]
    db.users.update_one({"user_id": "test-admin-001"}, {"$set": {"email": RESEND_SINK}})
    yield RESEND_SINK
    db.users.update_one({"user_id": "test-admin-001"}, {"$set": {"email": original}})


class TestTestEmailEndpoint:
    def test_requires_admin(self) -> None:
        assert requests.post(f"{API}/admin/email/test", timeout=15).status_code == 401
        assert requests.post(f"{API}/admin/email/test", headers=BUYER_H, timeout=15).status_code == 403

    def test_key_is_valid_and_failure_reason_is_surfaced(self) -> None:
        """example.com recipient → Resend rejects the `to` field: proves the key itself is accepted and the
           reason reaches the admin as JSON (424), instead of being swallowed by a Cloudflare 5xx page."""
        r = requests.post(f"{API}/admin/email/test", headers=ADMIN_H, timeout=30)
        assert r.status_code == 424, r.text
        detail = r.json()["detail"]
        assert detail.startswith("Email could not be sent: ")
        assert "api key is invalid" not in detail.lower(), "RESEND_API_KEY is being rejected by Resend"
        assert "`to` field" in detail

    def test_delivers_to_signed_in_admin(self, admin_with_deliverable_email: str) -> None:
        r = requests.post(f"{API}/admin/email/test", headers=ADMIN_H, timeout=30)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] and body["id"]
        assert body["to"] == admin_with_deliverable_email
        assert body["sender"].endswith("@eternalbiolabs.ca")


class TestFailureHints:
    def test_revoked_key_hint(self) -> None:
        from emails import _hint
        assert "revoked or rotated" in _hint(Exception("API key is invalid"))
        assert "not verified" in _hint(Exception("The domain is not verified"))
        assert _hint(Exception("Invalid `to` field")) == ""

    def test_send_test_email_without_key_raises_clear_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from emails import send_test_email
        monkeypatch.setenv("RESEND_API_KEY", "")
        with pytest.raises(RuntimeError, match="not configured"):
            send_test_email(RESEND_SINK)
