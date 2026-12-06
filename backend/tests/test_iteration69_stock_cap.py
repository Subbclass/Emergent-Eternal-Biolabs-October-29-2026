"""Iteration 69 — hard stock cap at order time (bug: 10 units ordered with 4 in stock).
Pricing/validation runs through routes.orders._price_order directly (Turnstile stays armed)."""
from __future__ import annotations

import asyncio
import os
import re
import sys
import uuid
from collections.abc import Iterator

import pymongo
import pytest
import requests
from dotenv import load_dotenv
from fastapi import HTTPException

load_dotenv("/app/backend/.env")
sys.path.insert(0, "/app/backend")

with open("/app/frontend/.env") as fh:
    _m = re.search(r"REACT_APP_BACKEND_URL=(\S+)", fh.read())
API = f"{_m.group(1).rstrip('/')}/api"
SHIP = {"name": "Stock Tester", "line1": "1 Lab Rd", "city": "Ottawa", "province": "ON", "postal_code": "K1A 0B1", "country": "Canada"}
LOOP = asyncio.new_event_loop()


@pytest.fixture(scope="module")
def db() -> pymongo.database.Database:
    return pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]


@pytest.fixture
def bac_water(db) -> Iterator[dict]:
    """A product with exactly 4 in stock, like the real Bacteriostatic Water case."""
    doc = {"id": str(uuid.uuid4()), "name": "Bacteriostatic Water", "dosage": "TEST 30mL", "category": "Supplies", "price": 12.0,
           "image_url": "https://x/y.png", "in_stock": True, "stock_quantity": 4, "created_at": "2026-01-01T00:00:00+00:00"}
    db.products.insert_one(dict(doc))
    yield doc
    db.products.delete_one({"id": doc["id"]})
    db.orders.delete_many({"email": "stock.tester@example.com", "order_number": {"$regex": "^EB-TEST-"}})
    db.bundles.delete_many({"name": "Stock Test Stack"})


def _price(body: dict) -> dict:
    from models import OrderCreate, User
    from routes.orders import _price_order
    from core import db as adb

    async def run() -> dict:
        sess = await adb.user_sessions.find_one({"session_token": "buyer_test_session_token_001"})
        udoc = await adb.users.find_one({"user_id": sess["user_id"]}, {"_id": 0})
        return await _price_order(OrderCreate(**body), User(**{k: udoc.get(k) for k in User.model_fields if k in udoc}))
    return LOOP.run_until_complete(run())


def _order(items: list) -> dict:
    return {"items": items, "shipping_address": SHIP, "payment_method": "etransfer", "elapsed_ms": 9999, "research_ack": True}


def _pending_order(db, product_id: str, qty: int) -> None:
    db.orders.insert_one({"id": str(uuid.uuid4()), "order_number": f"EB-TEST-{uuid.uuid4().hex[:6]}", "email": "stock.tester@example.com",
                          "user_id": "TEST_stock_tester", "customer_name": "Stock Tester", "shipping_address": SHIP, "payment_method": "etransfer",
                          "status": "pending", "items": [{"product_id": product_id, "quantity": qty, "price": 12.0, "name": "x", "dosage": "y"}],
                          "subtotal": 12.0 * qty, "shipping": 0.0, "total": 12.0 * qty, "created_at": "2026-01-01T00:00:00+00:00"})


class TestStockCap:
    def test_cannot_order_more_than_in_stock(self, bac_water) -> None:
        with pytest.raises(HTTPException) as e:
            _price(_order([{"product_id": bac_water["id"], "quantity": 10}]))
        assert e.value.status_code == 400 and "Only 4 of Bacteriostatic Water TEST 30mL available" in e.value.detail
        assert _price(_order([{"product_id": bac_water["id"], "quantity": 4}]))["subtotal"] == 48.0

    def test_unpaid_orders_hold_stock(self, bac_water, db) -> None:
        _pending_order(db, bac_water["id"], 3)
        p = requests.get(f"{API}/products/{bac_water['id']}", timeout=15).json()
        assert p["stock_quantity"] == 4 and p["available_quantity"] == 1
        with pytest.raises(HTTPException) as e:
            _price(_order([{"product_id": bac_water["id"], "quantity": 2}]))
        assert "Only 1 of" in e.value.detail
        assert _price(_order([{"product_id": bac_water["id"], "quantity": 1}]))["subtotal"] == 12.0
        _pending_order(db, bac_water["id"], 1)
        with pytest.raises(HTTPException) as e:
            _price(_order([{"product_id": bac_water["id"], "quantity": 1}]))
        assert "sold out" in e.value.detail
        assert requests.get(f"{API}/products/{bac_water['id']}", timeout=15).json()["available_quantity"] == 0

    def test_out_of_stock_flag_blocks_even_with_count(self, bac_water, db) -> None:
        db.products.update_one({"id": bac_water["id"]}, {"$set": {"in_stock": False}})
        with pytest.raises(HTTPException) as e:
            _price(_order([{"product_id": bac_water["id"], "quantity": 1}]))
        assert "sold out" in e.value.detail

    def test_bundle_capped_by_its_scarcest_component(self, bac_water, db) -> None:
        other = db.products.find_one({"in_stock": True, "stock_quantity": {"$gte": 20}, "id": {"$ne": bac_water["id"]}}, {"_id": 0, "id": 1})
        bid = str(uuid.uuid4())
        db.bundles.insert_one({"id": bid, "name": "Stock Test Stack", "is_active": True, "pricing_mode": "percent", "percent_off": 10,
                               "components": [{"product_id": bac_water["id"], "quantity": 2}, {"product_id": other["id"], "quantity": 1}],
                               "created_at": "2026-01-01T00:00:00+00:00"})
        try:
            b = next(x for x in requests.get(f"{API}/bundles", timeout=15).json() if x["id"] == bid)
            assert b["available"] and b["available_quantity"] == 2  # 4 waters / 2 per stack
            with pytest.raises(HTTPException) as e:
                _price(_order([{"product_id": f"bundle:{bid}", "quantity": 3}]))
            assert "Only 2 of the Stock Test Stack" in e.value.detail
            assert _price(_order([{"product_id": f"bundle:{bid}", "quantity": 2}]))["subtotal"] > 0
            _pending_order(db, f"bundle:{bid}", 1)  # a pending stack holds 2 waters → 1 stack left, and only 2 loose waters
            b = next(x for x in requests.get(f"{API}/bundles", timeout=15).json() if x["id"] == bid)
            assert b["available_quantity"] == 1
            assert requests.get(f"{API}/products/{bac_water['id']}", timeout=15).json()["available_quantity"] == 2
        finally:
            db.bundles.delete_one({"id": bid})
