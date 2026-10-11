"""Iteration 42 regression: behaviour-preserving refactors of deps/orders/store/support/emails.
Turnstile-off order tests marked with @requires_turnstile_off (suite convention).
"""
import os
import re
import time
import uuid
from pathlib import Path

from collections.abc import Iterator

import pytest
import requests

_env: dict[str, str] = {}
for line in Path("/app/backend/.env").read_text().splitlines():
    if "=" in line and not line.strip().startswith("#"):
        k, v = line.split("=", 1)
        _env[k.strip()] = v.strip().strip('"')

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://checkout-fix-50.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"
BUYER = "buyer_test_session_token_001"
ADMIN = "admin_test_session_token_001"
GENERAL = "general_test_session_token_001"

H_BUYER = {"Authorization": f"Bearer {BUYER}"}
H_ADMIN = {"Authorization": f"Bearer {ADMIN}"}
H_GENERAL = {"Authorization": f"Bearer {GENERAL}"}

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


# -------------------- AUTH (deps.py) --------------------
class TestAuth:
    def test_me_with_bearer(self) -> None:
        r = requests.get(f"{API}/auth/me", headers=H_BUYER, timeout=15)
        assert r.status_code == 200, r.text
        assert r.json()["user_id"] == "test-buyer-001"

    def test_me_with_cookie(self) -> None:
        r = requests.get(f"{API}/auth/me", cookies={"session_token": BUYER}, timeout=15)
        assert r.status_code == 200
        assert r.json()["email"].endswith("@example.com")

    def test_no_token_401(self) -> None:
        r = requests.get(f"{API}/auth/me", timeout=15)
        assert r.status_code == 401
        assert "Not authenticated" in r.text

    def test_bogus_token_401(self) -> None:
        r = requests.get(f"{API}/auth/me", headers={"Authorization": "Bearer nonsense-token-xyz"}, timeout=15)
        assert r.status_code == 401
        assert "Invalid session" in r.text

    def test_prod_host_rejects_test_token(self) -> None:
        # Hit localhost:8001 directly so the Host header actually reaches the app
        # (external ingress rewrites host, so we must use in-cluster origin).
        r = requests.get("http://localhost:8001/api/auth/me",
                         headers={"Authorization": f"Bearer {BUYER}", "Host": "eternalbiolabs.ca"},
                         timeout=15)
        assert r.status_code == 401, r.text

    def test_admin_only_forbidden_for_buyer(self) -> None:
        r = requests.get(f"{API}/admin/orders", headers=H_BUYER, timeout=15)
        assert r.status_code == 403

    def test_admin_only_ok_for_admin(self) -> None:
        r = requests.get(f"{API}/admin/orders", headers=H_ADMIN, timeout=15)
        assert r.status_code == 200


# -------------------- SETTINGS (store.py update_settings) --------------------
DEFAULT_ETRANSFER_STEPS_COUNT = 3


@pytest.fixture(scope="module")
def _saved_settings() -> Iterator[dict]:
    r = requests.get(f"{API}/admin/settings", headers=H_GENERAL, timeout=15)
    assert r.status_code == 200
    original = r.json()
    yield original
    # restore
    restore = requests.put(f"{API}/admin/settings", json=original, headers=H_GENERAL, timeout=15)
    assert restore.status_code == 200, restore.text


class TestSettings:
    def test_roundtrip_unchanged(self, _saved_settings: dict) -> None:
        r = requests.put(f"{API}/admin/settings", json=_saved_settings, headers=H_GENERAL, timeout=15)
        assert r.status_code == 200, r.text

    def test_bad_shipping_mode(self, _saved_settings: dict) -> None:
        r = requests.put(f"{API}/admin/settings", json={**_saved_settings, "shipping_mode": "psychic"},
                         headers=H_GENERAL, timeout=15)
        assert r.status_code == 400

    def test_bad_rate_table_min_qty(self, _saved_settings: dict) -> None:
        bad = {**_saved_settings, "shipping_rate_table": [{"min_qty": 0, "standard": 5, "express": 5}]}
        r = requests.put(f"{API}/admin/settings", json=bad, headers=H_GENERAL, timeout=15)
        assert r.status_code == 400

    def test_negative_shipping_fee(self, _saved_settings: dict) -> None:
        r = requests.put(f"{API}/admin/settings", json={**_saved_settings, "shipping_fee": -1},
                         headers=H_GENERAL, timeout=15)
        assert r.status_code == 400

    def test_blank_etransfer_steps_falls_back(self, _saved_settings: dict) -> None:
        body = {**_saved_settings, "etransfer_steps": ["", "   ", ""]}
        r = requests.put(f"{API}/admin/settings", json=body, headers=H_GENERAL, timeout=15)
        assert r.status_code == 200, r.text
        steps = r.json()["etransfer_steps"]
        assert len(steps) == DEFAULT_ETRANSFER_STEPS_COUNT
        assert all(s.strip() for s in steps)

    def test_regular_admin_cannot_change_etransfer_email(self, _saved_settings: dict) -> None:
        body = {**_saved_settings, "etransfer_email": "spoof@example.com"}
        r = requests.put(f"{API}/admin/settings", json=body, headers=H_ADMIN, timeout=15)
        assert r.status_code == 403
        assert "super admin" in r.text.lower()

    def test_regular_admin_unchanged_etransfer_ok(self, _saved_settings: dict) -> None:
        r = requests.put(f"{API}/admin/settings", json=_saved_settings, headers=H_ADMIN, timeout=15)
        assert r.status_code == 200, r.text


# -------------------- ORDER CREATION (orders.py create_order) --------------------
@pytest.fixture(scope="module")
def cheap_product() -> str:
    s = requests.get(f"{API}/settings", timeout=15).json()
    r = requests.get(f"{API}/products", timeout=15)
    for p in r.json():
        if p.get("in_stock") and p.get("stock_quantity", 0) > 5 and p["price"] < s["free_shipping_threshold"]:
            return p["id"]
    pytest.skip("no suitable product")


@pytest.fixture
def cleanup_orders() -> Iterator[list[str]]:
    ids: list[str] = []
    yield ids
    for oid in ids:
        requests.delete(f"{API}/admin/orders/{oid}", headers=H_GENERAL, timeout=15)


@requires_turnstile_off
class TestOrderCreation:
    def test_missing_research_ack_400(self, cheap_product: str) -> None:
        r = _post_order(_body(cheap_product, research_ack=False))
        assert r.status_code == 400
        assert "research" in r.text.lower()

    def test_invalid_shipping_method_400(self, cheap_product: str) -> None:
        r = _post_order(_body(cheap_product, shipping_method="drone"))
        assert r.status_code == 400
        assert "shipping method" in r.text.lower()

    def test_card_disabled_400(self, cheap_product: str) -> None:
        r = _post_order(_body(cheap_product, payment_method="card"))
        assert r.status_code == 400

    def test_valid_standard_order(self, cheap_product: str, cleanup_orders: list[str]) -> None:
        s = requests.get(f"{API}/settings", timeout=15).json()
        r = _post_order(_body(cheap_product))
        assert r.status_code == 200, r.text
        o = r.json()
        cleanup_orders.append(o["id"])
        assert o["status"] == "pending"
        assert o["shipping_method"] == "standard"
        assert o["shipping_fee"] == s["shipping_fee"]
        expected_total = round(o["subtotal"] - o["discount_amount"] + o["shipping_fee"], 2)
        assert o["total"] == expected_total

    def test_valid_express_order(self, cheap_product: str, cleanup_orders: list[str]) -> None:
        s = requests.get(f"{API}/settings", timeout=15).json()
        r = _post_order(_body(cheap_product, shipping_method="express"))
        assert r.status_code == 200, r.text
        o = r.json()
        cleanup_orders.append(o["id"])
        assert o["shipping_fee"] == s["express_shipping_fee"]

    def test_redeem_points_and_restore(self, cheap_product: str) -> None:
        # confirm buyer has 500 pts
        me = requests.get(f"{API}/auth/me", headers=H_BUYER, timeout=15).json()
        assert me.get("points") == 500, f"expected 500 pts, got {me.get('points')}"
        r = _post_order(_body(cheap_product, redeem_points=True))
        assert r.status_code == 200, r.text
        o = r.json()
        try:
            assert o["rewards_discount"] == 5.0
            assert o["rewards_points_used"] == 500
            me2 = requests.get(f"{API}/auth/me", headers=H_BUYER, timeout=15).json()
            assert me2.get("points") == 0
        finally:
            d = requests.delete(f"{API}/admin/orders/{o['id']}", headers=H_GENERAL, timeout=15)
            assert d.status_code == 200
        me3 = requests.get(f"{API}/auth/me", headers=H_BUYER, timeout=15).json()
        assert me3.get("points") == 500


# -------------------- SUPPORT BOT (support.py) --------------------
class TestSupport:
    def test_anonymous_chat_streams(self) -> None:
        sid = f"regress-{uuid.uuid4().hex[:8]}"
        r = requests.post(f"{API}/support/chat",
                          json={"session_id": sid, "message": "What are your shipping options?"},
                          timeout=45)
        assert r.status_code == 200, r.text
        assert "text/plain" in r.headers.get("content-type", "").lower()
        assert len(r.text) > 0
        # cleanup
        requests.delete(f"{API}/admin/support/chats/{sid}", headers=H_ADMIN, timeout=15)

    def test_authed_chat_and_get(self) -> None:
        sid = f"regress-{uuid.uuid4().hex[:8]}"
        r = requests.post(f"{API}/support/chat",
                          json={"session_id": sid, "message": "What are your shipping options?"},
                          headers=H_BUYER, timeout=45)
        assert r.status_code == 200, r.text
        # read back
        g = requests.get(f"{API}/support/chat/{sid}", timeout=15)
        assert g.status_code == 200
        msgs = g.json()["messages"]
        assert len(msgs) >= 1
        assert any(m["role"] == "user" for m in msgs)
        # cleanup
        d = requests.delete(f"{API}/admin/support/chats/{sid}", headers=H_ADMIN, timeout=15)
        assert d.status_code == 200
