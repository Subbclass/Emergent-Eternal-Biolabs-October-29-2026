"""Iteration 50: Standard vs Express (Canada Post) shipping options.
Order-placing tests need TURNSTILE_SECRET_KEY blanked in backend/.env (suite convention).
"""
import os
import re
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import requests

_env: dict[str, str] = {}
for line in Path("/app/backend/.env").read_text().splitlines():
    if "=" in line and not line.strip().startswith("#"):
        k, v = line.split("=", 1)
        _env[k.strip()] = v.strip().strip('"')

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://checkout-fix-50.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"
GENERAL = _env.get("TEST_GENERAL_SESSION_TOKEN", "general_test_session_token_001")
BUYER = _env.get("TEST_BUYER_SESSION_TOKEN", "buyer_test_session_token_001")
H_ADMIN = {"Authorization": f"Bearer {GENERAL}"}
H_BUYER = {"Authorization": f"Bearer {BUYER}"}

requires_turnstile_off = pytest.mark.skipif(
    _env.get("TURNSTILE_SECRET_KEY", "") != "",
    reason="Turnstile enabled — skipping order-place path")


def _post_order(body: dict, retries: int = 8) -> requests.Response:
    r = requests.post(f"{API}/orders", json=body, headers=H_BUYER, timeout=30)
    for _ in range(retries):
        if r.status_code != 429:
            break
        m = re.search(r"(\d+)s", r.text)
        time.sleep(int(m.group(1)) + 2 if m else 45)
        r = requests.post(f"{API}/orders", json=body, headers=H_BUYER, timeout=30)
    return r


def _body(product_id: str, **over: object) -> dict:
    body = {
        "items": [{"product_id": product_id, "quantity": 1}],
        "shipping_address": {
            "name": "Ship Tester", "line1": "711 Seventh Ave", "city": "Vancouver",
            "province": "BC", "postal_code": "V6Z 1B8", "country": "Canada",
        },
        "payment_method": "etransfer", "elapsed_ms": 5000, "research_ack": True,
    }
    body.update(over)
    return body


@pytest.fixture(scope="module")
def settings() -> dict:
    r = requests.get(f"{API}/settings", timeout=15)
    assert r.status_code == 200
    return r.json()


@pytest.fixture(scope="module")
def cheap_product(settings: dict) -> str:
    """An in-stock product priced under the free-shipping threshold (so Standard is charged)."""
    r = requests.get(f"{API}/products", timeout=15)
    assert r.status_code == 200
    for p in r.json():
        if p.get("in_stock") and p.get("stock_quantity", 0) > 5 and p["price"] < settings["free_shipping_threshold"]:
            return p["id"]
    pytest.skip("no suitable product")


@pytest.fixture
def cleanup_orders() -> Iterator[list[str]]:
    ids: list[str] = []
    yield ids
    for oid in ids:
        requests.delete(f"{API}/admin/orders/{oid}", headers=H_ADMIN, timeout=15)


class TestSettingsExposeShippingOptions:
    def test_public_settings_have_express_fields(self, settings: dict) -> None:
        assert "express_shipping_fee" in settings
        assert "express_shipping_enabled" in settings
        assert settings["standard_shipping_eta"]
        assert settings["express_shipping_eta"]
        assert settings["express_shipping_fee"] >= 0

    def test_admin_can_update_express_fee_and_eta(self) -> None:
        cur = requests.get(f"{API}/admin/settings", headers=H_ADMIN, timeout=15).json()
        try:
            body = {**cur, "express_shipping_fee": 33.5, "express_shipping_eta": "next business day"}
            r = requests.put(f"{API}/admin/settings", json=body, headers=H_ADMIN, timeout=15)
            assert r.status_code == 200, r.text
            pub = requests.get(f"{API}/settings", timeout=15).json()
            assert pub["express_shipping_fee"] == 33.5
            assert pub["express_shipping_eta"] == "next business day"
        finally:
            requests.put(f"{API}/admin/settings", json=cur, headers=H_ADMIN, timeout=15)


@requires_turnstile_off
class TestOrderShippingMethod:
    def test_default_is_standard(self, cheap_product: str, settings: dict, cleanup_orders: list[str]) -> None:
        r = _post_order(_body(cheap_product))
        assert r.status_code == 200, r.text
        o = r.json()
        cleanup_orders.append(o["id"])
        assert o["shipping_method"] == "standard"
        assert o["shipping_fee"] == settings["shipping_fee"]

    def test_express_charges_express_fee(self, cheap_product: str, settings: dict, cleanup_orders: list[str]) -> None:
        r = _post_order(_body(cheap_product, shipping_method="express"))
        assert r.status_code == 200, r.text
        o = r.json()
        cleanup_orders.append(o["id"])
        assert o["shipping_method"] == "express"
        assert o["shipping_fee"] == settings["express_shipping_fee"]
        expected_total = round(o["subtotal"] - o["discount_amount"] - o["coupon_discount"] - o["rewards_discount"] + o["shipping_fee"], 2)
        assert o["total"] == expected_total

    def test_express_ignores_free_shipping_threshold(self, settings: dict, cleanup_orders: list[str]) -> None:
        r = requests.get(f"{API}/products", timeout=15)
        threshold = settings["free_shipping_threshold"]
        pick = next((p for p in r.json() if p.get("in_stock") and p.get("stock_quantity", 0) > 20), None)
        if not pick:
            pytest.skip("no stocked product")
        qty = int(threshold // pick["price"]) + 1
        r = _post_order(_body(pick["id"], shipping_method="express", items=[{"product_id": pick["id"], "quantity": qty}]))
        assert r.status_code == 200, r.text
        o = r.json()
        cleanup_orders.append(o["id"])
        assert o["subtotal"] - o["discount_amount"] >= threshold
        assert o["shipping_fee"] == settings["express_shipping_fee"]

    def test_invalid_method_400(self, cheap_product: str) -> None:
        r = _post_order(_body(cheap_product, shipping_method="drone"))
        assert r.status_code == 400
        assert "shipping method" in r.text.lower()

    def test_express_disabled_400(self, cheap_product: str) -> None:
        cur = requests.get(f"{API}/admin/settings", headers=H_ADMIN, timeout=15).json()
        try:
            requests.put(f"{API}/admin/settings", json={**cur, "express_shipping_enabled": False}, headers=H_ADMIN, timeout=15)
            r = _post_order(_body(cheap_product, shipping_method="express"))
            assert r.status_code == 400
            assert "express" in r.text.lower()
        finally:
            requests.put(f"{API}/admin/settings", json=cur, headers=H_ADMIN, timeout=15)
