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


class TestShippingMethods:
    """Single class on purpose: loadscope keeps all settings-mutating tests on one xdist worker."""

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
    def test_default_is_standard(self, cheap_product: str, settings: dict, cleanup_orders: list[str]) -> None:
        r = _post_order(_body(cheap_product))
        assert r.status_code == 200, r.text
        o = r.json()
        cleanup_orders.append(o["id"])
        assert o["shipping_method"] == "standard"
        assert o["shipping_fee"] == settings["shipping_fee"]

    @requires_turnstile_off
    def test_express_charges_express_fee(self, cheap_product: str, settings: dict, cleanup_orders: list[str]) -> None:
        r = _post_order(_body(cheap_product, shipping_method="express"))
        assert r.status_code == 200, r.text
        o = r.json()
        cleanup_orders.append(o["id"])
        assert o["shipping_method"] == "express"
        assert o["shipping_fee"] == settings["express_shipping_fee"]
        expected_total = round(o["subtotal"] - o["discount_amount"] - o["coupon_discount"] - o["rewards_discount"] + o["shipping_fee"], 2)
        assert o["total"] == expected_total

    @requires_turnstile_off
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

    @requires_turnstile_off
    def test_invalid_method_400(self, cheap_product: str) -> None:
        r = _post_order(_body(cheap_product, shipping_method="drone"))
        assert r.status_code == 400
        assert "shipping method" in r.text.lower()
    # --- modes: Manual = configured price always charged; Automatic = rate table by unit count + free Standard over threshold ---

    @staticmethod
    def _with_settings(patch: dict) -> dict:
        cur = requests.get(f"{API}/admin/settings", headers=H_ADMIN, timeout=15).json()
        r = requests.put(f"{API}/admin/settings", json={**cur, **patch}, headers=H_ADMIN, timeout=15)
        assert r.status_code == 200, r.text
        return cur

    @staticmethod
    def _restore(cur: dict) -> None:
        requests.put(f"{API}/admin/settings", json=cur, headers=H_ADMIN, timeout=15)

    @requires_turnstile_off
    def test_manual_mode_ignores_free_threshold(self, cleanup_orders: list[str]) -> None:
        pick = next(p for p in requests.get(f"{API}/products", timeout=15).json() if p.get("in_stock") and p.get("stock_quantity", 0) > 20)
        cur = self._with_settings({"shipping_mode": "manual", "shipping_fee": 12.5, "express_shipping_fee": 41.0, "free_shipping_threshold": 1.0})
        try:
            r = _post_order(_body(pick["id"], items=[{"product_id": pick["id"], "quantity": 3}]))
            assert r.status_code == 200, r.text
            o = r.json()
            cleanup_orders.append(o["id"])
            assert o["subtotal"] > 1.0
            assert o["shipping_fee"] == 12.5
            r2 = _post_order(_body(pick["id"], shipping_method="express"))
            assert r2.status_code == 200, r2.text
            cleanup_orders.append(r2.json()["id"])
            assert r2.json()["shipping_fee"] == 41.0
        finally:
            self._restore(cur)

    @requires_turnstile_off
    def test_automatic_rate_table_by_units(self, cleanup_orders: list[str]) -> None:
        pick = next(p for p in requests.get(f"{API}/products", timeout=15).json() if p.get("in_stock") and p.get("stock_quantity", 0) > 20)
        table = [{"min_qty": 1, "standard": 9.0, "express": 19.0}, {"min_qty": 4, "standard": 14.0, "express": 24.0}]
        cur = self._with_settings({"shipping_mode": "automatic", "shipping_rate_table": table, "free_shipping_threshold": 100000})
        try:
            pub = requests.get(f"{API}/settings", timeout=15).json()
            assert pub["shipping_mode"] == "automatic"
            assert [t["min_qty"] for t in pub["shipping_rate_table"]] == [1, 4]
            r = _post_order(_body(pick["id"], items=[{"product_id": pick["id"], "quantity": 2}]))
            assert r.status_code == 200, r.text
            cleanup_orders.append(r.json()["id"])
            assert r.json()["shipping_fee"] == 9.0
            r = _post_order(_body(pick["id"], shipping_method="express", items=[{"product_id": pick["id"], "quantity": 5}]))
            assert r.status_code == 200, r.text
            cleanup_orders.append(r.json()["id"])
            assert r.json()["shipping_fee"] == 24.0
        finally:
            self._restore(cur)

    def test_rate_table_validation(self) -> None:
        cur = requests.get(f"{API}/admin/settings", headers=H_ADMIN, timeout=15).json()
        bad = {**cur, "shipping_rate_table": [{"min_qty": 0, "standard": 5, "express": 5}]}
        assert requests.put(f"{API}/admin/settings", json=bad, headers=H_ADMIN, timeout=15).status_code == 400
        bad_mode = {**cur, "shipping_mode": "psychic"}
        assert requests.put(f"{API}/admin/settings", json=bad_mode, headers=H_ADMIN, timeout=15).status_code == 400
        dup = {**cur, "shipping_rate_table": [{"min_qty": 3, "standard": 5, "express": 6}, {"min_qty": 3, "standard": 7, "express": 8}, {"min_qty": 1, "standard": 1, "express": 2}]}
        r = requests.put(f"{API}/admin/settings", json=dup, headers=H_ADMIN, timeout=15)
        try:
            assert r.status_code == 200
            assert [(t["min_qty"], t["standard"]) for t in r.json()["shipping_rate_table"]] == [(1, 1.0), (3, 7.0)]
        finally:
            requests.put(f"{API}/admin/settings", json=cur, headers=H_ADMIN, timeout=15)

    @requires_turnstile_off
    def test_express_disabled_400(self, cheap_product: str) -> None:
        cur = requests.get(f"{API}/admin/settings", headers=H_ADMIN, timeout=15).json()
        try:
            requests.put(f"{API}/admin/settings", json={**cur, "express_shipping_enabled": False}, headers=H_ADMIN, timeout=15)
            r = _post_order(_body(cheap_product, shipping_method="express"))
            assert r.status_code == 400
            assert "express" in r.text.lower()
        finally:
            requests.put(f"{API}/admin/settings", json=cur, headers=H_ADMIN, timeout=15)
