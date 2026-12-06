"""Iteration 67 — per-coupon product toggles + 'reward points allowed' flag, and CoA fields detached from the product form.
Pricing is exercised through routes.orders._price_order directly (Turnstile stays armed; no HTTP order is placed)."""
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
ADMIN_H = {"Authorization": "Bearer general_test_session_token_001"}
BUYER_H = {"Authorization": "Bearer buyer_test_session_token_001"}
SHIP = {"name": "Scope Tester", "line1": "1 Lab Rd", "city": "Ottawa", "province": "ON", "postal_code": "K1A 0B1", "country": "Canada"}


@pytest.fixture(scope="module")
def db() -> pymongo.database.Database:
    return pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]


@pytest.fixture(scope="module")
def two_products() -> tuple[dict, dict]:
    ps = [p for p in requests.get(f"{API}/products", timeout=15).json() if p["in_stock"] and not p.get("volume_tiers") and p["price"] >= 40]
    return ps[0], ps[1]


@pytest.fixture
def coupon(db: pymongo.database.Database) -> Iterator[callable]:
    created: list[str] = []

    def make(**over: object) -> dict:
        body = {"discount_type": "percent", "discount_value": 10, "stackable": False, **over}
        r = requests.post(f"{API}/admin/coupons", headers=ADMIN_H, json=body, timeout=15)
        assert r.status_code == 200, r.text
        created.append(r.json()["id"])
        return r.json()
    yield make
    db.coupons.delete_many({"id": {"$in": created}})


LOOP = asyncio.new_event_loop()  # one loop for the module: the backend's Motor client binds to the first loop that uses it


def _price(body: dict, token: str = "buyer_test_session_token_001") -> dict:
    from models import OrderCreate, User
    from routes.orders import _price_order
    from core import db as adb

    async def run() -> dict:
        sess = await adb.user_sessions.find_one({"session_token": token})
        udoc = await adb.users.find_one({"user_id": sess["user_id"]}, {"_id": 0})
        user = User(**{k: udoc.get(k) for k in User.model_fields if k in udoc})
        return await _price_order(OrderCreate(**body), user)
    return LOOP.run_until_complete(run())


def _body(items: list, **extra: object) -> dict:
    return {"items": items, "shipping_address": SHIP, "payment_method": "etransfer", "elapsed_ms": 9999, "research_ack": True, **extra}


class TestCouponAdmin:
    def test_created_coupon_keeps_scope_and_points_flag(self, coupon, two_products) -> None:
        a, _ = two_products
        c = coupon(allow_points=False, excluded_product_ids=[a["id"], a["id"]], applies_to_bundles=False)
        assert not c["allow_points"] and c["excluded_product_ids"] == [a["id"]] and not c["applies_to_bundles"]
        row = next(x for x in requests.get(f"{API}/admin/coupons", headers=ADMIN_H, timeout=15).json()["coupons"] if x["id"] == c["id"])
        assert not row["allow_points"] and row["excluded_product_ids"] == [a["id"]]

    def test_validate_exposes_terms_and_update_resets_them(self, coupon, two_products) -> None:
        a, _ = two_products
        c = coupon(allow_points=False, excluded_product_ids=[a["id"]], applies_to_bundles=False)
        v = requests.post(f"{API}/coupons/validate", headers=BUYER_H, json={"code": c["code"]}, timeout=15).json()
        assert v["valid"] and not v["allow_points"] and v["excluded_product_ids"] == [a["id"]] and not v["applies_to_bundles"]
        r = requests.put(f"{API}/admin/coupons/{c['id']}", headers=ADMIN_H, timeout=15,
                         json={"discount_type": "percent", "discount_value": 10, "allow_points": True, "excluded_product_ids": [], "applies_to_bundles": True})
        assert r.status_code == 200 and r.json()["allow_points"] and r.json()["excluded_product_ids"] == []

    def test_scope_validation(self, two_products) -> None:
        r = requests.post(f"{API}/admin/coupons", headers=ADMIN_H, json={"discount_type": "percent", "discount_value": 5, "excluded_product_ids": ["ghost"]}, timeout=15)
        assert r.status_code == 400 and "no longer exists" in r.text
        every = [p["id"] for p in requests.get(f"{API}/products", timeout=15).json()]
        r = requests.post(f"{API}/admin/coupons", headers=ADMIN_H, json={"discount_type": "percent", "discount_value": 5, "excluded_product_ids": every, "applies_to_bundles": False}, timeout=15)
        assert r.status_code == 400 and "apply to nothing" in r.text

    def test_legacy_coupon_reads_with_defaults(self, db) -> None:
        code = f"LEG{uuid.uuid4().hex[:5].upper()}"
        db.coupons.insert_one({"id": str(uuid.uuid4()), "code": code, "discount_type": "percent", "discount_value": 5, "uses_count": 0,
                               "created_at": "2026-01-01T00:00:00+00:00"})  # pre-feature document: no scope/points fields
        try:
            v = requests.post(f"{API}/coupons/validate", headers=BUYER_H, json={"code": code}, timeout=15).json()
            assert v["allow_points"] and v["excluded_product_ids"] == [] and v["applies_to_bundles"]
        finally:
            db.coupons.delete_one({"code": code})


class TestPricing:
    def test_discount_only_on_covered_lines(self, coupon, two_products) -> None:
        a, b = two_products
        c = coupon(excluded_product_ids=[a["id"]])  # 10% off, product A switched off
        p = _price(_body([{"product_id": a["id"], "quantity": 1}, {"product_id": b["id"], "quantity": 2}], coupon_codes=[c["code"]]))
        assert p["coupon_discount"] == round(b["price"] * 2 * 0.10, 2)
        assert p["subtotal"] == round(a["price"] + b["price"] * 2, 2)

    def test_code_covering_nothing_in_cart_is_rejected(self, coupon, two_products) -> None:
        a, _ = two_products
        c = coupon(excluded_product_ids=[a["id"]])
        with pytest.raises(HTTPException) as e:
            _price(_body([{"product_id": a["id"], "quantity": 1}], coupon_codes=[c["code"]]))
        assert e.value.status_code == 400 and "doesn't apply to any item" in e.value.detail

    def test_stackable_capped_by_its_covered_lines(self, coupon, two_products) -> None:
        a, b = two_products
        primary = coupon(discount_value=10)
        stack = coupon(discount_type="fixed", discount_value=1000, stackable=True, excluded_product_ids=[a["id"]])  # $1000 off B only
        p = _price(_body([{"product_id": a["id"], "quantity": 1}, {"product_id": b["id"], "quantity": 1}], coupon_codes=[primary["code"], stack["code"]]))
        parts = {x["coupon"]["code"]: x["discount"] for x in p["coupons"]}
        assert parts[primary["code"]] == round((a["price"] + b["price"]) * 0.10, 2)
        assert parts[stack["code"]] == round(b["price"], 2)  # never more than the covered line's value

    def test_points_blocked_by_coupon(self, coupon, two_products, db) -> None:
        a, _ = two_products
        c = coupon(allow_points=False)
        sess = db.user_sessions.find_one({"session_token": "buyer_test_session_token_001"})
        before = (db.users.find_one({"user_id": sess["user_id"]}) or {}).get("points", 0)
        db.users.update_one({"user_id": sess["user_id"]}, {"$set": {"points": 500}})
        try:
            with pytest.raises(HTTPException) as e:
                _price(_body([{"product_id": a["id"], "quantity": 1}], coupon_codes=[c["code"]], redeem_points=True))
            assert e.value.status_code == 400 and "can't be combined with reward points" in e.value.detail
            ok = _price(_body([{"product_id": a["id"], "quantity": 1}], coupon_codes=[c["code"]], redeem_points=False))
            assert ok["coupon_discount"] == round(a["price"] * 0.10, 2) and ok["points_used"] == 0
            allowed = coupon(allow_points=True)
            with_pts = _price(_body([{"product_id": a["id"], "quantity": 1}], coupon_codes=[allowed["code"]], redeem_points=True))
            assert with_pts["points_used"] > 0
        finally:
            db.users.update_one({"user_id": sess["user_id"]}, {"$set": {"points": before}})

    def test_bundles_toggle(self, coupon, db) -> None:
        bundle = next((b for b in db.bundles.find({"is_active": True}, {"_id": 0, "id": 1, "components": 1})
                       if all(db.products.count_documents({"id": c["product_id"], "in_stock": True, "stock_quantity": {"$gte": c["quantity"]}})
                              for c in b.get("components", []))), None)
        if not bundle:
            pytest.skip("no fully in-stock bundle in this environment")
        c = coupon(applies_to_bundles=False)
        with pytest.raises(HTTPException):
            _price(_body([{"product_id": f"bundle:{bundle['id']}", "quantity": 1}], coupon_codes=[c["code"]]))
        on = coupon(applies_to_bundles=True)
        assert _price(_body([{"product_id": f"bundle:{bundle['id']}", "quantity": 1}], coupon_codes=[on["code"]]))["coupon_discount"] > 0


class TestCoaDetached:
    def test_product_save_never_touches_coa_fields(self, db) -> None:
        pid = str(uuid.uuid4())
        db.products.insert_one({"id": pid, "name": "CoA Keep", "category": "Test", "dosage": "1mg", "price": 1.0, "image_url": "https://x/y.png",
                                "in_stock": False, "stock_quantity": 0, "lab_result_url": "/api/files/keep.pdf", "purity": "99.9%", "lot_number": "L1",
                                "coa_test_date": "2026-01-01", "coa_lab": "Janoshik", "coa_file_url": "/api/files/keep.pdf"})
        try:
            r = requests.put(f"{API}/admin/products/{pid}", headers=ADMIN_H, timeout=30,
                             json={"name": "CoA Keep", "category": "Test", "dosage": "1mg", "price": 2.0, "image_url": "https://x/y.png", "stock_quantity": 0,
                                   "lab_result_url": None, "purity": None, "coa_lab": "should be ignored"})
            assert r.status_code == 200, r.text
            doc = db.products.find_one({"id": pid})
            assert doc["price"] == 2.0
            assert (doc["lab_result_url"], doc["purity"], doc["lot_number"], doc["coa_test_date"], doc["coa_lab"], doc["coa_file_url"]) == \
                ("/api/files/keep.pdf", "99.9%", "L1", "2026-01-01", "Janoshik", "/api/files/keep.pdf")
        finally:
            db.products.delete_one({"id": pid})
