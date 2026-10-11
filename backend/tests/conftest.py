"""Idempotently seed the shared test accounts, their sessions and the SP-TRACK1
fixture order before any suite run, so admin-side data cleanup (deleting test
users/orders from the live lists) never breaks the regression suite."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pymongo
import pytest
from dotenv import load_dotenv

load_dotenv("/app/backend/.env")
load_dotenv("/app/frontend/.env")


def _iso(days: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


_ACCOUNTS: list[tuple[str, str, str, dict, str]] = [
    ("test-buyer-001", "buyer.tester@example.com", "Buyer Tester", {}, "TEST_BUYER_SESSION_TOKEN"),
    ("test-admin-001", "admin.tester@example.com", "Admin Tester",
     {"is_admin": True}, "TEST_ADMIN_SESSION_TOKEN"),
    ("test-superadmin-001", "superadmin.tester@example.com", "Super Admin Tester",
     {"is_admin": True, "is_super_admin": True}, "TEST_SUPERADMIN_SESSION_TOKEN"),
    ("test-general-001", "general.tester@example.com", "General Tester",
     {"is_admin": True, "is_super_admin": True, "is_general_admin": True}, "TEST_GENERAL_SESSION_TOKEN"),
]


def _seed_fixture_order(db: pymongo.database.Database) -> None:
    if db.orders.find_one({"id": "test-track-order-001"}):
        return
    prod = db.products.find_one({}, {"_id": 0, "id": 1, "name": 1, "dosage": 1}) or {}
    db.orders.insert_one({
        "id": "test-track-order-001", "order_number": "SP-TRACK1",
        "user_id": "test-buyer-001", "email": "buyer.tester@example.com",
        "customer_name": "Buyer Tester",
        "items": [{"product_id": prod.get("id", "unknown"), "name": prod.get("name", "Peptide"),
                   "dosage": prod.get("dosage", ""), "price": 35.0, "quantity": 2,
                   "discount_percent": 0.0}],
        "subtotal": 70.0, "discount_percent": 0.0, "discount_amount": 0.0,
        "rewards_discount": 0.0, "rewards_points_used": 0, "points_earned": 0,
        "coupon_code": None, "coupon_discount": 0.0,
        "shipping_fee": 20.0, "total": 90.0, "status": "shipped",
        "created_at": _iso(-3), "verified_at": _iso(-2),
        "tracking_number": "9999 0000 1111 CA",
        "shipping_address": {"name": "Buyer Tester", "line1": "100 King St W", "line2": "",
                             "city": "Toronto", "province": "Ontario",
                             "postal_code": "M5V 2T6", "phone": "416-555-0100"},
    })


def pytest_configure(config: pytest.Config) -> None:  # runs once per xdist worker; all writes idempotent
    db = pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
    for uid, email, name, roles, token_key in _ACCOUNTS:
        if not db.users.find_one({"user_id": uid}):
            doc: dict = {"user_id": uid, "email": email, "name": name, "picture": None,
                         "is_admin": False, "is_super_admin": False, "is_general_admin": False,
                         "is_blocked": False, "points": 0, "created_at": _iso()}
            doc.update(roles)
            db.users.insert_one(doc)
        token = os.environ[token_key]
        db.user_sessions.update_one(
            {"session_token": token},
            {"$set": {"user_id": uid, "expires_at": _iso(7), "is_test": True},
             "$setOnInsert": {"created_at": _iso()}},
            upsert=True)
    _seed_fixture_order(db)


def pytest_unconfigure(config: pytest.Config) -> None:
    """Guard tests deliberately trip anti-bot checks; drop their entries so the admin log stays meaningful."""
    db = pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
    db.order_rejections.delete_many({"user_id": {"$in": [a[0] for a in _ACCOUNTS]}})
