# Iteration 66: sanity on studio render + auto-render on save + bundle reshoot guards (public URL)
import os
import requests
import pytest

BASE = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
if not BASE:
    with open("/app/frontend/.env") as f:
        for line in f:
            if line.startswith("REACT_APP_BACKEND_URL="):
                BASE = line.split("=", 1)[1].strip().rstrip("/")
ADMIN = {"Authorization": "Bearer general_test_session_token_001"}
BUYER = {"Authorization": "Bearer buyer_test_session_token_001"}
PREFIX = "/api/files/eternal-biolabs/products-v4/"


def _payload(**kw):
    base = {"name": "TEST_Sanity Peptide", "category": "Test", "dosage": "7mg", "price": 1, "description": "x"}
    base.update(kw)
    return base


# Studio render endpoint auth + validation
def test_studio_render_auth_and_validation():
    r = requests.post(f"{BASE}/api/admin/products/studio-render", json={"name": "BPC-157", "dosage": "10mg"}, headers=ADMIN)
    assert r.status_code == 200
    url = r.json()["image_url"]
    assert url == PREFIX + "bpc-157-10mg.jpg"
    img = requests.get(BASE + url)
    assert img.status_code == 200 and img.headers["content-type"].startswith("image/jpeg")
    assert requests.post(f"{BASE}/api/admin/products/studio-render", json={"name": "x", "dosage": ""}).status_code == 401
    assert requests.post(f"{BASE}/api/admin/products/studio-render", json={"name": "x", "dosage": ""}, headers=BUYER).status_code == 403
    assert requests.post(f"{BASE}/api/admin/products/studio-render", json={"name": "   ", "dosage": "1mg"}, headers=ADMIN).status_code == 400


# Create (no image) → auto render; PUT '' → rerender; PUT https → kept
def test_create_update_image_rules():
    payload = _payload()
    payload.pop("image_url", None)
    r = requests.post(f"{BASE}/api/admin/products", json=payload, headers=ADMIN)
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    try:
        assert r.json()["image_url"] == PREFIX + "test-sanity-peptide-7mg.jpg"
        assert requests.get(BASE + r.json()["image_url"]).status_code == 200
        r2 = requests.put(f"{BASE}/api/admin/products/{pid}", json=_payload(dosage="8mg", image_url=""), headers=ADMIN)
        assert r2.status_code == 200 and r2.json()["image_url"] == PREFIX + "test-sanity-peptide-8mg.jpg"
        ext = "https://images.example.com/x.jpg"
        r3 = requests.put(f"{BASE}/api/admin/products/{pid}", json=_payload(image_url=ext), headers=ADMIN)
        assert r3.status_code == 200 and r3.json()["image_url"] == ext
        got = [p for p in requests.get(f"{BASE}/api/products").json() if p["id"] == pid]
        assert got and got[0]["image_url"] == ext
    finally:
        d = requests.delete(f"{BASE}/api/admin/products/{pid}", headers=ADMIN)
        assert d.status_code == 200


# Bulk bundle status scope + buyer cannot start reshoot
def test_bundle_bulk_guards():
    r = requests.get(f"{BASE}/api/admin/bundles/generate-missing", headers=ADMIN)
    assert r.status_code == 200 and "scope" in r.json()
    assert requests.post(f"{BASE}/api/admin/bundles/generate-missing?all=true", headers=BUYER).status_code == 403
    assert requests.post(f"{BASE}/api/admin/bundles/generate-missing?all=true").status_code == 401
