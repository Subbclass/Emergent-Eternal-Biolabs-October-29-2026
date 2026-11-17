"""Iteration 66 — email campaign CRM: subscribers, permanent suppression (unsubscribe respected everywhere),
segments, campaign CRUD/validation/preview, tracking + one-click unsubscribe, account preference, cron auth.
No real email is sent by these tests."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Iterator

import pytest
import requests
from pymongo import MongoClient

with open("/app/frontend/.env") as fh:
    BASE = re.search(r"REACT_APP_BACKEND_URL=(\S+)", fh.read()).group(1).rstrip("/")
API = f"{BASE}/api"
ADMIN_H = {"Authorization": "Bearer general_test_session_token_001"}
BUYER_H = {"Authorization": "Bearer buyer_test_session_token_001"}


def _env(key: str) -> str:
    with open("/app/backend/.env") as fh:
        return re.search(rf"^{key}=(.*)$", fh.read(), re.M).group(1).strip().strip('"').strip("'")


db = MongoClient(_env("MONGO_URL"))[_env("DB_NAME")]


def _purge(email: str) -> None:
    for col in ("subscribers", "suppressions", "consent_events", "resubscribe_tokens"):
        db[col].delete_many({"email": email})


@pytest.fixture
def email() -> Iterator[str]:
    e = f"crm_{uuid.uuid4().hex[:10]}@example.com"
    yield e
    _purge(e)


@pytest.fixture
def campaign() -> Iterator[dict]:
    r = requests.post(f"{API}/admin/campaigns", headers=ADMIN_H, timeout=15, json={
        "name": f"Test {uuid.uuid4().hex[:6]}", "subject": "Hi {first_name}", "headline": "Head",
        "body": "Para one.\n\n- bullet **bold**\n- two", "button_text": "Shop", "button_url": "https://eternalbiolabs.ca/shop", "segment": "signups"})
    assert r.status_code == 200, r.text
    c = r.json()
    yield c
    db.campaigns.delete_one({"id": c["id"]})
    db.campaign_sends.delete_many({"campaign_id": c["id"]})


def _unsubscribed_via_link(email: str) -> str:
    """Sign the address up, then unsubscribe it through its link; returns the subscriber token."""
    requests.post(f"{API}/newsletter/subscribe", json={"email": email}, timeout=15)
    token = db.subscribers.find_one({"email": email})["token"]
    requests.post(f"{API}/newsletter/unsubscribe/{token}", json={}, timeout=15)
    return token


class TestAccess:
    def test_admin_routes_need_admin(self) -> None:
        for path in ("/admin/campaigns", "/admin/campaigns/segments", "/admin/subscribers", "/admin/suppressions", "/admin/campaign-settings"):
            assert requests.get(f"{API}{path}", timeout=15).status_code == 401, path
            assert requests.get(f"{API}{path}", headers=BUYER_H, timeout=15).status_code == 403, path
        assert requests.post(f"{API}/admin/campaigns/draft", headers=BUYER_H, json={"brief": "x" * 10}, timeout=15).status_code == 403

    def test_cron_requires_secret_and_dedupes(self) -> None:
        assert requests.post(f"{API}/cron/campaigns", timeout=15).status_code == 401
        rid = f"t-{uuid.uuid4().hex[:8]}"
        h = {"Authorization": f"Bearer {_env('WEBHOOK_CRON_SECRET')}", "X-Webhook-Id": rid}
        assert requests.post(f"{API}/cron/campaigns", headers=h, json={"run_id": rid, "data": None}, timeout=15).json()["status"] == "accepted"
        assert requests.post(f"{API}/cron/campaigns", headers=h, timeout=15).json()["status"] == "duplicate"


class TestSubscribersAndSuppression:
    def test_signup_then_unsubscribe_via_link(self, email: str) -> None:
        assert requests.post(f"{API}/newsletter/subscribe", json={"email": email, "name": "Casey Q"}, timeout=15).json()["status"] == "ok"
        sub = db.subscribers.find_one({"email": email})
        assert sub["status"] == "subscribed" and sub["source"] == "signup"
        info = requests.get(f"{API}/newsletter/unsubscribe/{sub['token']}", timeout=15).json()
        assert info["status"] == "subscribed" and "@example.com" in info["email"] and email not in info["email"]  # masked
        out = requests.post(f"{API}/newsletter/unsubscribe/{sub['token']}", json={"reason": "too many"}, timeout=15).json()
        assert out["status"] == "unsubscribed"
        assert db.suppressions.find_one({"email": email})["source"] == "email link"
        assert db.subscribers.find_one({"email": email})["status"] == "unsubscribed"
        assert db.consent_events.count_documents({"email": email, "event": "unsubscribed"}) == 1

    def test_suppression_survives_admin_add_sync_and_public_signup(self, email: str) -> None:
        _unsubscribed_via_link(email)
        r = requests.post(f"{API}/admin/subscribers", headers=ADMIN_H, json={"email": email, "consent_note": "they asked us"}, timeout=15)
        assert r.status_code == 409
        requests.post(f"{API}/admin/subscribers/sync", headers=ADMIN_H, timeout=30)
        assert db.subscribers.find_one({"email": email})["status"] == "unsubscribed"
        assert requests.post(f"{API}/newsletter/subscribe", json={"email": email}, timeout=15).json()["status"] == "ok"  # same reply as a fresh sign-up
        assert db.subscribers.find_one({"email": email})["status"] == "unsubscribed"

    def test_owner_confirmation_lifts_suppression(self, email: str) -> None:
        _unsubscribed_via_link(email)
        db.resubscribe_tokens.insert_one({"token": f"t{uuid.uuid4().hex}", "email": email, "created_at": datetime.now(timezone.utc)})
        ct = db.resubscribe_tokens.find_one({"email": email})["token"]
        assert requests.post(f"{API}/newsletter/confirm/{ct}", timeout=15).json()["status"] == "subscribed"
        assert not db.suppressions.find_one({"email": email})
        assert db.subscribers.find_one({"email": email})["status"] == "subscribed"
        assert requests.post(f"{API}/newsletter/confirm/{ct}", timeout=15).status_code == 404  # single use

    def test_admin_manual_add_requires_consent_note_and_honeypot_ignored(self, email: str) -> None:
        assert requests.post(f"{API}/admin/subscribers", headers=ADMIN_H, json={"email": email, "consent_note": "ok"}, timeout=15).status_code == 422
        r = requests.post(f"{API}/admin/subscribers", headers=ADMIN_H, json={"email": email, "consent_note": "asked by email June 2"}, timeout=15)
        assert r.status_code == 200 and r.json()["source"] == "manual"
        bot = f"bot_{uuid.uuid4().hex[:6]}@example.com"
        assert requests.post(f"{API}/newsletter/subscribe", json={"email": bot, "website": "http://spam"}, timeout=15).json()["status"] == "ok"
        assert not db.subscribers.find_one({"email": bot})
        assert requests.post(f"{API}/newsletter/subscribe", json={"email": "not-an-email"}, timeout=15).status_code == 400

    def test_admin_unsubscribe_and_customer_sync(self, email: str) -> None:
        sub = requests.post(f"{API}/admin/subscribers", headers=ADMIN_H, json={"email": email, "consent_note": "phone request"}, timeout=15).json()
        assert requests.post(f"{API}/admin/subscribers/{sub['id']}/unsubscribe", headers=ADMIN_H, timeout=15).json()["ok"]
        assert db.suppressions.find_one({"email": email})["source"] == "admin"
        rows = requests.get(f"{API}/admin/subscribers", headers=ADMIN_H, params={"q": email}, timeout=30).json()
        assert rows["rows"][0]["status"] == "unsubscribed" and "token" not in rows["rows"][0]
        sup = requests.get(f"{API}/admin/suppressions", headers=ADMIN_H, params={"q": email}, timeout=15).json()
        assert sup and sup[0]["email"] == email
        # account holders appear as customers after a sync
        buyer = db.users.find_one({"user_id": db.user_sessions.find_one({"session_token": "buyer_test_session_token_001"})["user_id"]})
        assert db.subscribers.find_one({"email": buyer["email"].lower()})["source"] == "customer"


def _sent_send(campaign: dict, email: str) -> str:
    """A delivered (non-test) send for this campaign; returns its tracking token."""
    token = f"tok{uuid.uuid4().hex}"
    db.campaign_sends.insert_one({"id": str(uuid.uuid4()), "campaign_id": campaign["id"], "email": email, "token": token, "status": "sent", "clicks": 0})
    db.campaigns.update_one({"id": campaign["id"]}, {"$set": {"base_url": BASE, "status": "sent"}})
    return token


class TestCampaigns:
    def test_validation(self) -> None:
        bad = {"name": "x", "segment": "vip"}
        assert requests.post(f"{API}/admin/campaigns", headers=ADMIN_H, json=bad, timeout=15).status_code == 400
        assert requests.post(f"{API}/admin/campaigns", headers=ADMIN_H, json={"name": "x", "button_url": "javascript:alert(1)"}, timeout=15).status_code == 400
        assert requests.post(f"{API}/admin/campaigns", headers=ADMIN_H, json={"name": "   "}, timeout=15).status_code == 400

    def test_preview_has_unsubscribe_footer_and_formatting(self, campaign: dict) -> None:
        settings = requests.get(f"{API}/admin/campaign-settings", headers=ADMIN_H, timeout=15).json()
        html = requests.get(f"{API}/admin/campaigns/{campaign['id']}/preview", headers=ADMIN_H, timeout=15).text
        assert "/unsubscribe/preview" in html and settings["mailing_address"] in html
        assert "<li" in html and "<strong>bold</strong>" in html and "Hi General" not in html  # headline shows, subject personalization not in body
        assert "laboratory research purposes only" in html
        unsaved = requests.post(f"{API}/admin/campaigns/preview", headers=ADMIN_H, timeout=15,
                                json={"name": "p", "body": "Hello {first_name}", "segment": "all"})
        assert unsaved.status_code == 200 and "Hello General" in unsaved.text

    def test_send_guards(self, campaign: dict) -> None:
        empty = requests.post(f"{API}/admin/campaigns", headers=ADMIN_H, json={"name": "Empty", "segment": "signups"}, timeout=15).json()
        try:
            assert requests.post(f"{API}/admin/campaigns/{empty['id']}/send", headers=ADMIN_H, timeout=15).status_code == 400  # no subject/body
            assert requests.post(f"{API}/admin/campaigns/{empty['id']}/schedule", headers=ADMIN_H, json={"scheduled_at": "2020-01-01T00:00:00Z"}, timeout=15).status_code == 400
        finally:
            db.campaigns.delete_one({"id": empty["id"]})
        future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        r = requests.post(f"{API}/admin/campaigns/{campaign['id']}/schedule", headers=ADMIN_H, json={"scheduled_at": future}, timeout=15)
        assert r.status_code == 200 and r.json()["status"] == "scheduled"
        r = requests.post(f"{API}/admin/campaigns/{campaign['id']}/cancel", headers=ADMIN_H, timeout=15)
        assert r.json()["status"] == "draft" and not r.json()["scheduled_at"]
        assert requests.post(f"{API}/admin/campaigns/{campaign['id']}/cancel", headers=ADMIN_H, timeout=15).status_code == 409

    def test_sent_campaign_is_locked(self, campaign: dict) -> None:
        db.campaigns.update_one({"id": campaign["id"]}, {"$set": {"status": "sent"}})
        assert requests.put(f"{API}/admin/campaigns/{campaign['id']}", headers=ADMIN_H, json={"name": "renamed"}, timeout=15).status_code == 409
        assert requests.delete(f"{API}/admin/campaigns/{campaign['id']}", headers=ADMIN_H, timeout=15).status_code == 409

    def test_open_pixel_and_click_redirects(self, campaign: dict, email: str) -> None:
        token = _sent_send(campaign, email)
        gif = requests.get(f"{API}/t/o/{token}.gif", timeout=15)
        assert gif.status_code == 200 and gif.headers["content-type"] == "image/gif" and gif.headers["cache-control"].startswith("no-store")
        requests.get(f"{API}/t/o/{token}.gif", timeout=15)
        r = requests.get(f"{API}/t/c/{token}/1", allow_redirects=False, timeout=15)
        assert r.status_code == 302 and r.headers["location"] == "https://eternalbiolabs.ca/shop"
        r = requests.get(f"{API}/t/c/{token}/42", allow_redirects=False, timeout=15)
        assert r.status_code == 302 and "eternalbiolabs" in r.headers["location"]  # unknown index never becomes an open redirect
        stats = requests.get(f"{API}/admin/campaigns/{campaign['id']}", headers=ADMIN_H, timeout=15).json()["stats"]
        assert (stats["opens"], stats["unique_opens"], stats["clicks"], stats["unique_clicks"]) == (2, 1, 1, 1)
        rec = requests.get(f"{API}/admin/campaigns/{campaign['id']}/recipients", headers=ADMIN_H, timeout=15).json()["rows"][0]
        assert rec["clicks"] == 1 and rec["opened_at"] and "token" not in rec

    def test_one_click_unsubscribe_from_campaign_link(self, campaign: dict, email: str) -> None:
        token = _sent_send(campaign, email)
        assert requests.post(f"{API}/t/u/{token}", data={"List-Unsubscribe": "One-Click"}, timeout=15).json()["ok"]
        assert requests.get(f"{API}/t/u/{token}", allow_redirects=False, timeout=15).headers["location"].endswith(f"/unsubscribe/{token}")
        stats = requests.get(f"{API}/admin/campaigns/{campaign['id']}", headers=ADMIN_H, timeout=15).json()["stats"]
        assert stats["unsubscribes"] == 1
        assert db.suppressions.find_one({"email": email})["source"].startswith("one-click")
        assert requests.get(f"{API}/newsletter/unsubscribe/{token}", timeout=15).json()["status"] == "unsubscribed"
        rec = requests.get(f"{API}/admin/campaigns/{campaign['id']}/recipients", headers=ADMIN_H, timeout=15).json()["rows"][0]
        assert rec["unsubscribed_at"]

    def test_test_send_token_changes_nothing(self, campaign: dict) -> None:
        token = f"test-{uuid.uuid4().hex}"
        db.campaign_sends.insert_one({"id": str(uuid.uuid4()), "campaign_id": campaign["id"], "email": "admin@example.com", "token": token, "is_test": True, "status": "sent"})
        assert requests.get(f"{API}/newsletter/unsubscribe/{token}", timeout=15).json()["status"] == "test"
        assert requests.post(f"{API}/newsletter/unsubscribe/{token}", json={}, timeout=15).json()["status"] == "test"
        assert not db.suppressions.find_one({"email": "admin@example.com"})

    def test_segments_and_settings(self) -> None:
        seg = requests.get(f"{API}/admin/campaigns/segments", headers=ADMIN_H, timeout=30).json()["segments"]
        assert [s["key"] for s in seg] == ["all", "customers", "never_ordered", "lapsed_60", "signups"]
        assert all(isinstance(s["count"], int) for s in seg)
        assert requests.put(f"{API}/admin/campaign-settings", headers=ADMIN_H, json={"from_name": "Eternal Biolabs", "reply_to": "nope", "mailing_address": "x"}, timeout=15).status_code in (400, 422)
        before = requests.get(f"{API}/admin/campaign-settings", headers=ADMIN_H, timeout=15).json()
        r = requests.put(f"{API}/admin/campaign-settings", headers=ADMIN_H, json={**before, "reply_to": "support@eternalbiolabs.ca"}, timeout=15)
        assert r.status_code == 200 and r.json()["reply_to"] == "support@eternalbiolabs.ca"
        requests.put(f"{API}/admin/campaign-settings", headers=ADMIN_H, json=before, timeout=15)


class TestAccountPreference:
    def test_buyer_can_opt_out_and_back_in(self) -> None:
        buyer_email = db.users.find_one({"user_id": db.user_sessions.find_one({"session_token": "buyer_test_session_token_001"})["user_id"]})["email"].lower()
        assert requests.get(f"{API}/me/marketing", timeout=15).status_code == 401
        try:
            assert not requests.put(f"{API}/me/marketing", headers=BUYER_H, json={"subscribed": False}, timeout=15).json()["subscribed"]
            assert db.suppressions.find_one({"email": buyer_email})["source"] == "account"
            assert not requests.get(f"{API}/me/marketing", headers=BUYER_H, timeout=15).json()["subscribed"]
            assert requests.put(f"{API}/me/marketing", headers=BUYER_H, json={"subscribed": True}, timeout=15).json()["subscribed"]
            assert not db.suppressions.find_one({"email": buyer_email})
            assert db.subscribers.find_one({"email": buyer_email})["status"] == "subscribed"
        finally:
            db.suppressions.delete_many({"email": buyer_email})
            db.subscribers.update_one({"email": buyer_email}, {"$set": {"status": "subscribed"}})
            db.consent_events.delete_many({"email": buyer_email, "source": "account"})
