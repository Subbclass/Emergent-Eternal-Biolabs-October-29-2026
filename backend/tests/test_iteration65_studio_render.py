"""Iteration 65 — auto white-studio render for new products + bundle hero re-shoot.
   studio-render endpoint, auto-render on create/update when image_url is blank, bundle manifest migration, bulk ?all=true guard."""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

import pytest
import requests

with open("/app/frontend/.env") as fh:
    _m = re.search(r"REACT_APP_BACKEND_URL=(\S+)", fh.read())
BASE = _m.group(1).rstrip("/")
API = f"{BASE}/api"
ADMIN_H = {"Authorization": "Bearer general_test_session_token_001"}
BUYER_H = {"Authorization": "Bearer buyer_test_session_token_001"}
BUNDLE_MANIFEST = Path("/app/backend/bundle_images.json")
PRODUCT = {"name": "Studio Test Peptide", "category": "Test", "dosage": "7mg", "price": 1.0, "description": "t", "stock_quantity": 0}


@pytest.fixture
def product():
    created = []
    yield created
    for pid in created:
        requests.delete(f"{API}/admin/products/{pid}", headers=ADMIN_H, timeout=15)


def test_studio_render_is_admin_only_and_needs_a_name() -> None:
    body = {"name": "BPC-157", "dosage": "10mg"}
    assert requests.post(f"{API}/admin/products/studio-render", json=body, timeout=15).status_code == 401
    assert requests.post(f"{API}/admin/products/studio-render", json=body, headers=BUYER_H, timeout=15).status_code == 403
    assert requests.post(f"{API}/admin/products/studio-render", json={"name": "  "}, headers=ADMIN_H, timeout=15).status_code == 400


def test_studio_render_reproduces_the_v4_product_photo() -> None:
    """Same name/dosage → same path as the v4 manifest and byte-identical image (deterministic master scene)."""
    r = requests.post(f"{API}/admin/products/studio-render", json={"name": "BPC-157", "dosage": "10mg"}, headers=ADMIN_H, timeout=60)
    assert r.status_code == 200
    assert r.json()["image_url"] == "/api/files/eternal-biolabs/products-v4/bpc-157-10mg.jpg"
    img = requests.get(BASE + r.json()["image_url"], timeout=30)
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
    assert img.content == Path("/app/scripts/output/vials_v4/bpc-157-10mg.jpg").read_bytes()


def test_create_without_image_auto_renders_and_update_rerenders(product: list) -> None:
    name = f"Studio Test {uuid.uuid4().hex[:6]}"
    r = requests.post(f"{API}/admin/products", json={**PRODUCT, "name": name}, headers=ADMIN_H, timeout=60)
    assert r.status_code == 200, r.text
    p = r.json()
    product.append(p["id"])
    slug = re.sub(r"[^a-z0-9]+", "-", f"{name} 7mg".lower()).strip("-")
    assert p["image_url"] == f"/api/files/eternal-biolabs/products-v4/{slug}.jpg"
    img = requests.get(BASE + p["image_url"], timeout=30)
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg" and len(img.content) > 40_000
    # Editing the dosage with the image cleared → a fresh render for the new label
    r = requests.put(f"{API}/admin/products/{p['id']}", json={**PRODUCT, "name": name, "dosage": "12mg", "image_url": ""}, headers=ADMIN_H, timeout=60)
    assert r.status_code == 200, r.text
    assert r.json()["image_url"] == f"/api/files/eternal-biolabs/products-v4/{slug[:-3]}12mg.jpg"
    # An explicit image is left alone
    r = requests.put(f"{API}/admin/products/{p['id']}", json={**PRODUCT, "name": name, "image_url": "https://example.com/x.png"}, headers=ADMIN_H, timeout=30)
    assert r.json()["image_url"] == "https://example.com/x.png"


def _manifest() -> dict:
    return json.loads(BUNDLE_MANIFEST.read_text())


def _matched_bundles(manifest: dict) -> list:
    """(manifest entry, live bundle) pairs for the manifest bundles that exist in this environment."""
    bundles = {b["name"].lower(): b for b in requests.get(f"{API}/admin/bundles", headers=ADMIN_H, timeout=20).json()}
    return [(e, bundles[e["name"].lower()]) for e in manifest["entries"] if e["name"].lower() in bundles]


def test_bundle_manifest_is_well_formed() -> None:
    manifest = _manifest()
    assert manifest["version"] >= 1 and len(manifest["entries"]) >= 10
    for e in manifest["entries"]:
        assert e["path"].startswith("eternal-biolabs/bundles/")
        assert e["size"] > 100_000 and e["content_type"].startswith("image/")


def test_matching_bundles_are_migrated() -> None:
    """Migration ran once (image_version pinned); an admin re-shoot afterwards may legitimately have replaced the hero."""
    manifest = _manifest()
    matched = _matched_bundles(manifest)
    assert matched, "no manifest bundle exists in this environment"
    for e, b in matched:
        assert b.get("image_version") == manifest["version"], f"{e['name']} not migrated"
        assert b["image_url"].startswith("/api/files/eternal-biolabs/bundles/")


def test_matching_bundle_heroes_serve() -> None:
    for _, b in _matched_bundles(_manifest()):
        img = requests.get(BASE + b["image_url"], timeout=30)
        assert img.status_code == 200 and img.headers["content-type"].startswith("image/") and len(img.content) > 100_000


def test_bulk_reshoot_all_is_admin_only_and_status_reports_scope() -> None:
    assert requests.post(f"{API}/admin/bundles/generate-missing?all=true", headers=BUYER_H, timeout=15).status_code == 403
    s = requests.get(f"{API}/admin/bundles/generate-missing", headers=ADMIN_H, timeout=15).json()
    assert s["scope"] in ("missing", "all")
