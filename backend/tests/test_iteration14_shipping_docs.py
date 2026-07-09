"""Iteration 14 - Backend tests for ship_from setting persistence and verify stock decrement.

Feature: Admin Settings ship_from string persisted via PUT /api/admin/settings and
exposed via GET /api/settings (default '').
"""
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://peptide-checkout-12.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"

from dotenv import load_dotenv
load_dotenv("/app/backend/.env")
ADMIN_TOKEN = os.environ["TEST_ADMIN_SESSION_TOKEN"]
BUYER_TOKEN = os.environ["TEST_BUYER_SESSION_TOKEN"]
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}", "Content-Type": "application/json"}
BUYER_HEADERS = {"Authorization": f"Bearer {BUYER_TOKEN}", "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def baseline_settings() -> dict:
    r = requests.get(f"{API}/settings", timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


class TestSettingsShipFrom:
    """GET /api/settings must include ship_from field and PUT persists it."""

    def test_settings_includes_ship_from(self, baseline_settings: dict) -> None:
        assert "ship_from" in baseline_settings, "GET /api/settings missing ship_from"
        assert isinstance(baseline_settings["ship_from"], str)

    def test_put_settings_persists_multiline_ship_from(self, baseline_settings: dict) -> None:
        ship_from = "Eternal Biolabs\n55 Lab Rd\nToronto, ON  M5V 2T6"
        payload = {**baseline_settings, "ship_from": ship_from}
        # strip _key fields if any (defensive)
        r = requests.put(f"{API}/admin/settings", json=payload, headers=ADMIN_HEADERS, timeout=10)
        assert r.status_code == 200, r.text
        assert r.json().get("ship_from") == ship_from

        # verify persistence via GET
        r2 = requests.get(f"{API}/settings", timeout=10)
        assert r2.status_code == 200
        assert r2.json().get("ship_from") == ship_from

    def test_restore_ship_from_empty(self, baseline_settings: dict) -> None:
        payload = {**baseline_settings, "ship_from": ""}
        r = requests.put(f"{API}/admin/settings", json=payload, headers=ADMIN_HEADERS, timeout=10)
        assert r.status_code == 200
        r2 = requests.get(f"{API}/settings", timeout=10)
        assert r2.json().get("ship_from") == ""


class TestVerifyStockDecrement:
    """Regression: verifying a pending order decrements product stock by qty."""

    SEED_ORDER_ID = "iter14-verify-stock-order"
    SEED_ORDER_NUMBER = "SP-STK14"

    @classmethod
    def setup_class(cls) -> None:
        # Direct Mongo seed pending order with a real product id
        from pymongo import MongoClient
        from datetime import datetime, timezone
        client = MongoClient("mongodb://localhost:27017")
        db = client["test_database"]
        product = db.products.find_one({"stock_quantity": {"$gte": 3}}, {"_id": 0})
        assert product, "No product with stock available for seed"
        cls.product_id = product["id"]
        cls.initial_stock = product["stock_quantity"]
        cls.qty = 2
        db.orders.delete_one({"id": cls.SEED_ORDER_ID})
        db.orders.insert_one({
            "id": cls.SEED_ORDER_ID,
            "order_number": cls.SEED_ORDER_NUMBER,
            "user_id": "test-buyer-001",
            "email": "buyer.tester@example.com",
            "customer_name": "Buyer Tester",
            "items": [{"product_id": cls.product_id, "name": product["name"], "dosage": product.get("dosage", "10mg"), "price": 70.0, "quantity": cls.qty}],
            "subtotal": 140.0, "shipping_fee": 0.0, "discount_amount": 0.0, "discount_percent": 0.0, "total": 140.0,
            "status": "pending",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "shipping_address": {"name": "Buyer Tester", "line1": "123 Main St", "city": "Toronto", "province": "Ontario", "postal_code": "M5V 2T6", "country": "Canada"},
        })
        cls._client = client

    @classmethod
    def teardown_class(cls) -> None:
        cls._client.orders.delete_one({"id": cls.SEED_ORDER_ID}) if False else None
        # actually delete
        db = cls._client["test_database"]
        db.orders.delete_one({"id": cls.SEED_ORDER_ID})
        # restore stock if the test decremented it (in case cancel didn't run)
        # We handled restore via cancel in the test; nothing else to do here.
        cls._client.close()

    def test_verify_decrements_stock_and_cancel_restores(self) -> None:
        db = self._client["test_database"]
        before = db.products.find_one({"id": self.product_id})["stock_quantity"]
        # verify
        r = requests.put(f"{API}/admin/orders/{self.SEED_ORDER_ID}/status",
                         json={"status": "verified"}, headers=ADMIN_HEADERS, timeout=10)
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "verified"
        after = db.products.find_one({"id": self.product_id})["stock_quantity"]
        assert after == before - self.qty, f"expected stock {before - self.qty}, got {after}"
        # cancel to restore
        r2 = requests.put(f"{API}/admin/orders/{self.SEED_ORDER_ID}/status",
                          json={"status": "cancelled"}, headers=ADMIN_HEADERS, timeout=10)
        assert r2.status_code == 200
        restored = db.products.find_one({"id": self.product_id})["stock_quantity"]
        assert restored == before, f"expected stock restored to {before}, got {restored}"
