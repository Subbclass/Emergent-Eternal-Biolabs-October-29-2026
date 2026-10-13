"""Iteration 55 — review-request cron (platform cron → POST /api/cron/review-requests).
   Replaces the old in-process hourly loop. 10-day delay after `completed_at`, one email per order,
   +20 points copy. Orders are inserted straight into Mongo so the suite runs with Turnstile ARMED.
"""
from __future__ import annotations

import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone

import pymongo
import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/backend/.env")

with open("/app/frontend/.env") as fh:
    _m = re.search(r"REACT_APP_BACKEND_URL=(\S+)", fh.read())
API = f"{_m.group(1).rstrip('/')}/api"
CRON_H = {"Authorization": f"Bearer {os.environ['WEBHOOK_CRON_SECRET']}"}
ADMIN_H = {"Authorization": f"Bearer {os.environ['TEST_ADMIN_SESSION_TOKEN']}"}


def _iso(days_ago: int = 0) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


@pytest.fixture(scope="module")
def db() -> pymongo.database.Database:
    return pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]


def _insert_completed(db: pymongo.database.Database, days_ago: int, sent: str | None = None) -> str:
    oid = f"test-rr-{uuid.uuid4().hex[:8]}"
    db.orders.insert_one({
        "id": oid, "order_number": f"SP-{oid[-6:].upper()}", "user_id": "test-buyer-001",
        "email": "delivered@resend.dev", "customer_name": "Buyer Tester",
        "items": [{"product_id": "no-such-product", "name": "Peptide", "dosage": "5mg", "price": 50.0, "quantity": 1, "discount_percent": 0.0}],
        "subtotal": 50.0, "discount_percent": 0.0, "discount_amount": 0.0, "rewards_discount": 0.0, "rewards_points_used": 0,
        "points_earned": 0, "coupon_code": None, "coupon_discount": 0.0, "coupons_applied": [], "shipping_fee": 20.0, "total": 70.0,
        "status": "completed", "created_at": _iso(days_ago + 3), "completed_at": _iso(days_ago), "review_reminder_sent_at": sent,
        "shipping_address": {"name": "Buyer Tester", "line1": "100 King St W", "line2": "", "city": "Toronto", "province": "Ontario",
                             "postal_code": "M5V 2T6", "phone": "416-555-0100"},
    })
    return oid


def _fire(headers: dict | None = None, **kw: object) -> requests.Response:
    return requests.post(f"{API}/cron/review-requests", headers=headers or {}, timeout=15, **kw)


def _wait_sent(db: pymongo.database.Database, oid: str, expect: bool, timeout: float = 8.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        doc = db.orders.find_one({"id": oid}, {"review_reminder_sent_at": 1})
        if bool(doc.get("review_reminder_sent_at")) == expect:
            return True
        time.sleep(0.4)
    return bool(db.orders.find_one({"id": oid})["review_reminder_sent_at"]) == expect


class TestCronAuth:
    def test_missing_wrong_and_malformed_auth_rejected(self) -> None:
        assert _fire().status_code == 401
        assert _fire({"Authorization": "Bearer nope"}).status_code == 401
        assert _fire({"Authorization": os.environ["WEBHOOK_CRON_SECRET"]}).status_code == 401
        assert _fire(ADMIN_H).status_code == 401  # admin sessions are not cron credentials

    def test_invalid_json_body_400(self) -> None:
        r = requests.post(f"{API}/cron/review-requests", headers={**CRON_H, "Content-Type": "application/json"}, data="{not json", timeout=15)
        assert r.status_code == 400

    def test_envelope_accepted_and_duplicate_run_id_acked(self, db: pymongo.database.Database) -> None:
        run_id = f"test-run-{uuid.uuid4().hex[:10]}"
        env = {"event": "schedule.triggered", "schedule_id": "review-requests", "run_id": run_id, "dispatch_time": _iso(), "job_id": "j", "data": None}
        try:
            r1 = _fire(CRON_H, json=env)
            assert r1.status_code == 202 and r1.json()["status"] == "accepted"
            r2 = _fire({**CRON_H, "X-Webhook-Id": run_id}, json=env)
            assert r2.status_code == 202 and r2.json()["status"] == "duplicate"
            assert db.cron_runs.count_documents({"run_id": run_id}) == 1
        finally:
            db.cron_runs.delete_many({"run_id": run_id})

    def test_empty_body_is_fine(self) -> None:
        assert _fire(CRON_H).status_code == 202


class TestReviewRequestPass:
    def test_sends_once_for_10_day_old_delivery_only(self, db: pymongo.database.Database) -> None:
        old = _insert_completed(db, days_ago=11)
        fresh = _insert_completed(db, days_ago=5)
        already = _insert_completed(db, days_ago=30, sent=_iso(20))
        before_stamp = db.orders.find_one({"id": already})["review_reminder_sent_at"]
        try:
            assert _fire(CRON_H).status_code == 202
            assert _wait_sent(db, old, True), "11-day-old delivered order must get its review request"
            assert _wait_sent(db, fresh, False, timeout=2), "5-day-old order must wait"
            assert db.orders.find_one({"id": already})["review_reminder_sent_at"] == before_stamp
            stamp = db.orders.find_one({"id": old})["review_reminder_sent_at"]
            assert _fire(CRON_H).status_code == 202
            time.sleep(1.5)
            assert db.orders.find_one({"id": old})["review_reminder_sent_at"] == stamp, "never re-sent"
        finally:
            db.orders.delete_many({"id": {"$in": [old, fresh, already]}})

    def test_pending_and_shipped_orders_are_ignored(self, db: pymongo.database.Database) -> None:
        oid = _insert_completed(db, days_ago=15)
        db.orders.update_one({"id": oid}, {"$set": {"status": "shipped"}})
        try:
            assert _fire(CRON_H).status_code == 202
            assert _wait_sent(db, oid, False, timeout=2)
        finally:
            db.orders.delete_one({"id": oid})


class TestWiring:
    def test_crons_yml_declares_daily_schedule(self) -> None:
        import yaml
        with open("/app/.emergent/crons.yml") as fh:
            cfg = yaml.safe_load(fh)
        entries = cfg["crons"]
        assert 1 <= len(entries) <= 5
        rr = next(e for e in entries if e["name"] == "review-requests")
        assert rr["endpoint"] == "{{BASE_URL}}/api/cron/review-requests" and rr["method"] == "POST"
        assert rr["cron"] == "0 10 * * *" and rr["timezone"] == "America/Toronto"
        assert set(rr) <= {"name", "description", "cron", "timezone", "endpoint", "method", "enabled"}

    def test_in_process_loop_removed_and_delay_is_10_days(self) -> None:
        with open("/app/backend/server.py") as fh:
            assert "review_reminder_loop" not in fh.read()
        with open("/app/backend/routes/orders.py") as fh:
            src = fh.read()
        assert "REVIEW_REMINDER_DELAY_DAYS = 10" in src and "async def review_reminder_loop" not in src
        with open("/app/backend/emails.py") as fh:
            body = fh.read()
        assert "20 reward points" in body and "{delay_days} days since your order was delivered" in body
