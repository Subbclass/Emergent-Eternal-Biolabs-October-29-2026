"""
Iteration 13 - Site Mode (Under Construction) backend tests
- GET /api/site-mode (public)
- PUT /api/admin/site-mode (admin only)
- GET /api/settings should include under_construction field
"""
import os
import requests
import pytest

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://peptide-checkout-12.preview.emergentagent.com").rstrip("/")

from dotenv import load_dotenv
load_dotenv("/app/backend/.env")
ADMIN_TOKEN = os.environ["TEST_ADMIN_SESSION_TOKEN"]
BUYER_TOKEN = os.environ["TEST_BUYER_SESSION_TOKEN"]


@pytest.fixture
def api() -> requests.Session:
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    return s


@pytest.fixture
def admin_client() -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "Content-Type": "application/json",
        "Authorization": f"Bearer {ADMIN_TOKEN}",
    })
    return s


@pytest.fixture
def buyer_client() -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "Content-Type": "application/json",
        "Authorization": f"Bearer {BUYER_TOKEN}",
    })
    return s


# --- GET /api/site-mode is public ---
def test_get_site_mode_public(api: requests.Session) -> None:
    r = api.get(f"{BASE_URL}/api/site-mode")
    assert r.status_code == 200
    data = r.json()
    assert "under_construction" in data
    assert isinstance(data["under_construction"], bool)


# --- PUT /api/admin/site-mode requires auth ---
def test_put_site_mode_requires_auth(api: requests.Session) -> None:
    r = api.put(f"{BASE_URL}/api/admin/site-mode", json={"under_construction": False})
    assert r.status_code in (401, 403), f"Expected 401/403, got {r.status_code} {r.text}"


# --- PUT /api/admin/site-mode rejects non-admin ---
def test_put_site_mode_rejects_buyer(buyer_client: requests.Session) -> None:
    r = buyer_client.put(f"{BASE_URL}/api/admin/site-mode", json={"under_construction": False})
    assert r.status_code == 403, f"Expected 403, got {r.status_code} {r.text}"


# --- PUT admin -> ON persists (verified via GET) ---
def test_admin_set_site_mode_on_persists(admin_client: requests.Session, api: requests.Session) -> None:
    r = admin_client.put(f"{BASE_URL}/api/admin/site-mode", json={"under_construction": True})
    assert r.status_code == 200
    assert r.json().get("under_construction")

    g = api.get(f"{BASE_URL}/api/site-mode")
    assert g.status_code == 200
    assert g.json().get("under_construction")


# --- PUT admin -> OFF persists (verified via GET) ---
def test_admin_set_site_mode_off_persists(admin_client: requests.Session, api: requests.Session) -> None:
    r = admin_client.put(f"{BASE_URL}/api/admin/site-mode", json={"under_construction": False})
    assert r.status_code == 200
    assert not r.json().get("under_construction")

    g = api.get(f"{BASE_URL}/api/site-mode")
    assert g.status_code == 200
    assert not g.json().get("under_construction")


# --- GET /api/settings includes under_construction ---
def test_settings_includes_under_construction(api: requests.Session, admin_client: requests.Session) -> None:
    # Set to a known value first
    admin_client.put(f"{BASE_URL}/api/admin/site-mode", json={"under_construction": True})
    r = api.get(f"{BASE_URL}/api/settings")
    assert r.status_code == 200
    data = r.json()
    assert "under_construction" in data, f"settings missing under_construction: keys={list(data.keys())}"
    assert data["under_construction"]
    # cleanup: back off
    admin_client.put(f"{BASE_URL}/api/admin/site-mode", json={"under_construction": False})
    r2 = api.get(f"{BASE_URL}/api/settings")
    assert not r2.json().get("under_construction")


# --- Ensure the current state ends OFF for downstream frontend tests ---
def test_zzz_final_state_off(admin_client: requests.Session, api: requests.Session) -> None:
    admin_client.put(f"{BASE_URL}/api/admin/site-mode", json={"under_construction": False})
    g = api.get(f"{BASE_URL}/api/site-mode")
    assert not g.json().get("under_construction")
