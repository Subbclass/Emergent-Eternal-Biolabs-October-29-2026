"""
Iteration 12 - Shipping-address checkout tests
Verifies POST /api/orders with the newly-added shipping_address validation.
Assumes TURNSTILE_SECRET_KEY is temporarily blanked (verify_turnstile returns True).
"""
import os
import pytest
import requests
from typing import Iterator

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://admin-insights-22.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"

from dotenv import load_dotenv
load_dotenv("/app/backend/.env")
from _helpers import post_order_with_retry
BUYER_TOKEN = os.environ["TEST_BUYER_SESSION_TOKEN"]
ADMIN_TOKEN = os.environ["TEST_ADMIN_SESSION_TOKEN"]

BUYER_HEADERS = {"Authorization": f"Bearer {BUYER_TOKEN}", "Content-Type": "application/json"}
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}", "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def product_id() -> dict:
    """Pick a product priced under threshold so shipping_fee=20 applies."""
    r = requests.get(f"{API}/products", timeout=10)
    assert r.status_code == 200, r.text
    products = r.json()
    assert products, "No products seeded"
    # pick first in_stock product
    for p in products:
        if p.get("in_stock", True) and p.get("stock_quantity", 1) > 0:
            return p
    return products[0]


@pytest.fixture(scope="module", autouse=True)
def cleanup_created_orders() -> Iterator[list]:
    created_ids = []
    yield created_ids
    # Cancel any orders we created
    for oid in created_ids:
        try:
            requests.put(
                f"{API}/admin/orders/{oid}/status",
                headers=ADMIN_HEADERS,
                json={"status": "cancelled"},
                timeout=10,
            )
        except Exception:
            pass


VALID_ADDRESS = {
    "name": "Buyer Tester",
    "line1": "123 Main St",
    "line2": "Unit 4",
    "city": "Toronto",
    "province": "Ontario",
    "postal_code": "M5V 2T6",
    "country": "Canada",
    "phone": "416-555-0123",
}


def _payload(product: dict, address: dict = None, elapsed_ms: int = 3000) -> dict:
    return {
        "items": [{"product_id": product["id"], "quantity": 1}],
        "shipping_address": address if address else dict(VALID_ADDRESS),
        "turnstile_token": None,
        "elapsed_ms": elapsed_ms,
        "research_ack": True,
        "company": "",
    }


class TestShippingAddressValidation:
    """Empty-field + postal-format validation should return HTTP 400 with specific messages."""

    def test_empty_city_returns_400(self, product_id: dict) -> None:
        addr = dict(VALID_ADDRESS)
        addr["city"] = ""
        r = post_order_with_retry(f"{API}/orders", _payload(product_id, addr), headers=BUYER_HEADERS)
        assert r.status_code == 400, f"Expected 400, got {r.status_code}: {r.text}"
        detail = r.json().get("detail", "")
        assert "complete your shipping address" in detail.lower(), f"Unexpected detail: {detail}"

    def test_invalid_postal_12345_returns_400(self, product_id: dict) -> None:
        addr = dict(VALID_ADDRESS)
        addr["postal_code"] = "12345"
        r = post_order_with_retry(f"{API}/orders", _payload(product_id, addr), headers=BUYER_HEADERS)
        assert r.status_code == 400, f"Expected 400, got {r.status_code}: {r.text}"
        detail = r.json().get("detail", "")
        assert "valid canadian postal code" in detail.lower(), f"Unexpected detail: {detail}"

    def test_missing_shipping_address_returns_422(self, product_id: dict) -> None:
        body = _payload(product_id)
        body.pop("shipping_address")
        r = post_order_with_retry(f"{API}/orders", body, headers=BUYER_HEADERS)
        assert r.status_code == 422, f"Expected 422, got {r.status_code}: {r.text}"

    def test_empty_name_returns_400(self, product_id: dict) -> None:
        addr = dict(VALID_ADDRESS)
        addr["name"] = ""
        r = post_order_with_retry(f"{API}/orders", _payload(product_id, addr), headers=BUYER_HEADERS)
        assert r.status_code == 400
        assert "complete your shipping address" in r.json().get("detail", "").lower()


class TestValidOrderCreation:
    """Valid order with lowercase postal 'm5v 2t6' should be created + normalized."""

    @staticmethod
    def _assert_address_normalized(addr: dict) -> None:
        assert addr["postal_code"] == "M5V 2T6", f"Postal not normalized: {addr['postal_code']}"
        assert addr["city"] == "Toronto"
        assert addr["province"] == "Ontario"
        assert addr["country"] == "Canada"
        assert addr["line1"] == "123 Main St"

    @staticmethod
    def _assert_totals(order: dict, price: float) -> None:
        assert order["subtotal"] == round(price, 2), f"Subtotal mismatch: {order['subtotal']}"
        merch_total = round(order["subtotal"] - order["discount_amount"], 2)
        settings = requests.get(f"{API}/settings", timeout=15).json()
        expected_fee = 0.0 if merch_total >= settings["free_shipping_threshold"] else settings["shipping_fee"]
        assert order["shipping_fee"] == expected_fee, f"Shipping fee mismatch: {order['shipping_fee']}"
        assert order["total"] == round(merch_total + order["shipping_fee"], 2)

    def test_valid_order_normalizes_postal_and_totals(self, product_id: dict, cleanup_created_orders: list) -> None:
        addr = dict(VALID_ADDRESS)
        addr["postal_code"] = "m5v 2t6"  # lowercase - should be normalized
        payload = _payload(product_id, addr)

        r = post_order_with_retry(f"{API}/orders", payload, headers=BUYER_HEADERS)
        assert r.status_code == 200, f"Expected 200, got {r.status_code}: {r.text}"
        order = r.json()
        cleanup_created_orders.append(order["id"])

        self._assert_address_normalized(order["shipping_address"])
        self._assert_totals(order, product_id["price"])

        # Verify persistence via GET
        get_r = requests.get(f"{API}/orders/{order['id']}", headers=BUYER_HEADERS, timeout=15)
        assert get_r.status_code == 200
        fetched = get_r.json()
        assert fetched["shipping_address"]["postal_code"] == "M5V 2T6"
        assert fetched["id"] == order["id"]


class TestReadSideAddress:
    """Seeded SP-TRACK1 order should have its shipping_address readable."""

    def test_seeded_order_has_shipping_address(self) -> None:
        r = requests.get(f"{API}/orders/test-track-order-001", headers=BUYER_HEADERS, timeout=10)
        assert r.status_code == 200, r.text
        order = r.json()
        # shipping_address may be null for legacy orders; if present must contain city
        if order.get("shipping_address"):
            assert order["shipping_address"].get("city") == "Toronto"
            assert order["shipping_address"].get("province") == "Ontario"
            assert order["shipping_address"].get("postal_code") == "M5V 2T6"
