"""Iteration 8 backend tests — customizable e-transfer steps in StoreSettings."""
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://admin-insights-22.preview.emergentagent.com").rstrip("/")
# E-transfer settings changes now require super admin (intentional restriction) — use the general admin token.
ADMIN_TOKEN = os.environ.get("TEST_GENERAL_SESSION_TOKEN", "general_test_session_token_001")
BUYER_TOKEN = os.environ.get("TEST_BUYER_SESSION_TOKEN", "buyer_test_session_token_001")

DEFAULT_STEPS = [
    "Send {AMOUNT} to {ETRANSFER_EMAIL} (recipient: {RECIPIENT_NAME})",
    "Send it from {YOUR_EMAIL} — the email on your account. We match the sender email and exact amount to verify your payment.",
    "Include your order number {ORDER_NUMBER} in the transfer message.",
]


@pytest.fixture(scope="module")
def admin_headers() -> dict:
    return {"Authorization": f"Bearer {ADMIN_TOKEN}", "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def original_settings() -> dict:
    """Snapshot current settings so we can restore them at teardown."""
    r = requests.get(f"{BASE_URL}/api/settings", timeout=15)
    r.raise_for_status()
    return r.json()


# --------- 1. Public GET /api/settings ---------
class TestGetSettings:
    def test_returns_etransfer_steps(self) -> None:
        r = requests.get(f"{BASE_URL}/api/settings", timeout=15)
        assert r.status_code == 200
        data = r.json()
        assert "etransfer_steps" in data
        assert isinstance(data["etransfer_steps"], list)
        assert len(data["etransfer_steps"]) >= 1

    def test_default_steps_contain_placeholders(self) -> None:
        """If DB has no override, must fall back to DEFAULT_ETRANSFER_STEPS containing all 5 placeholders."""
        r = requests.get(f"{BASE_URL}/api/settings", timeout=15)
        assert r.status_code == 200
        joined = " ".join(r.json()["etransfer_steps"])
        # Placeholders that appear in default steps
        for token in ["{AMOUNT}", "{ETRANSFER_EMAIL}", "{RECIPIENT_NAME}", "{YOUR_EMAIL}", "{ORDER_NUMBER}"]:
            assert token in joined, f"Missing placeholder {token} in etransfer_steps: {joined}"


# --------- 2. Admin PUT /api/admin/settings ---------
class TestUpdateSettingsEtransferSteps:
    def test_persist_custom_steps(self, admin_headers: dict, original_settings: dict) -> None:
        payload = {**original_settings, "etransfer_steps": [
            "TEST: e-transfer {AMOUNT} to {ETRANSFER_EMAIL}",
            "Autodeposit is enabled — no security question needed.",
        ]}
        r = requests.put(f"{BASE_URL}/api/admin/settings", json=payload, headers=admin_headers, timeout=15)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["etransfer_steps"] == [
            "TEST: e-transfer {AMOUNT} to {ETRANSFER_EMAIL}",
            "Autodeposit is enabled — no security question needed.",
        ]
        # verify persistence via public GET
        g = requests.get(f"{BASE_URL}/api/settings", timeout=15)
        assert g.json()["etransfer_steps"] == data["etransfer_steps"]

    def test_empty_strings_stripped(self, admin_headers: dict, original_settings: dict) -> None:
        payload = {**original_settings, "etransfer_steps": [
            "  ",  # whitespace only -> strip -> drop
            "Real step {AMOUNT}",
            "",  # empty -> drop
            "Second real",
        ]}
        r = requests.put(f"{BASE_URL}/api/admin/settings", json=payload, headers=admin_headers, timeout=15)
        assert r.status_code == 200
        assert r.json()["etransfer_steps"] == ["Real step {AMOUNT}", "Second real"]

    def test_empty_list_resets_to_defaults(self, admin_headers: dict, original_settings: dict) -> None:
        payload = {**original_settings, "etransfer_steps": []}
        r = requests.put(f"{BASE_URL}/api/admin/settings", json=payload, headers=admin_headers, timeout=15)
        assert r.status_code == 200
        assert r.json()["etransfer_steps"] == DEFAULT_STEPS

    def test_admin_settings_requires_admin(self) -> None:
        r = requests.put(f"{BASE_URL}/api/admin/settings",
                         json={"etransfer_email": "x@x.com", "etransfer_name": "x", "instructions": "x",
                               "etransfer_steps": [], "volume_discounts": [],
                               "free_shipping_threshold": 300, "shipping_fee": 20},
                         headers={"Authorization": f"Bearer {BUYER_TOKEN}", "Content-Type": "application/json"},
                         timeout=15)
        assert r.status_code == 403

    def test_frontend_style_payload_with_objects_rejected_or_stripped(self, admin_headers: dict, original_settings: dict) -> None:
        """
        The admin UI (AdminSettings.js) currently sends etransfer_steps as list[dict{text,_key}]
        (because it does NOT strip client-side before PUT). Document backend behaviour.
        """
        payload = {**original_settings, "etransfer_steps": [
            {"text": "Step 1 {AMOUNT}", "_key": "abc"},
            {"text": "Step 2", "_key": "def"},
        ]}
        r = requests.put(f"{BASE_URL}/api/admin/settings", json=payload, headers=admin_headers, timeout=15)
        # Pydantic model expects List[str] -> should 422
        assert r.status_code == 422, f"Expected 422 for dict-shaped steps, got {r.status_code}: {r.text[:400]}"


# --------- 3. Regression: other settings still saveable ---------
class TestRegressionSettings:
    def test_save_email_name_thresholds_and_tiers(self, admin_headers: dict, original_settings: dict) -> None:
        payload = {
            "etransfer_email": original_settings["etransfer_email"],
            "etransfer_name": original_settings["etransfer_name"],
            "instructions": original_settings["instructions"],
            "etransfer_steps": [],  # reset to default
            "volume_discounts": [
                {"min_qty": 3, "percent": 5.0},
                {"min_qty": 5, "percent": 8.0},
                {"min_qty": 10, "percent": 12.0},
                {"min_qty": 15, "percent": 15.0},
            ],
            "free_shipping_threshold": 300.0,
            "shipping_fee": 20.0,
        }
        r = requests.put(f"{BASE_URL}/api/admin/settings", json=payload, headers=admin_headers, timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["free_shipping_threshold"] == 300.0
        assert d["shipping_fee"] == 20.0
        assert d["etransfer_steps"] == DEFAULT_STEPS
        assert len(d["volume_discounts"]) == 4


# --------- 4. Teardown / restore ---------
def test_zzz_restore_defaults(admin_headers: dict, original_settings: dict) -> None:
    """Final test: reset etransfer_steps to defaults + preserve rest of original settings."""
    payload = {**original_settings, "etransfer_steps": []}
    r = requests.put(f"{BASE_URL}/api/admin/settings", json=payload, headers=admin_headers, timeout=15)
    assert r.status_code == 200
    assert r.json()["etransfer_steps"] == DEFAULT_STEPS
