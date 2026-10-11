"""Iteration 34 — In-app traffic analytics.

Covers:
  * POST /api/track (validation, bot-UA filtering, /admin path exclusion, product_id extraction)
  * GET /api/admin/analytics (auth, totals math, bounce rate, durations, daily/hourly series,
    top pages, top products)
"""
from __future__ import annotations

import os
import uuid

import pymongo
import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/frontend/.env")
load_dotenv("/app/backend/.env")
BASE_URL = os.environ["REACT_APP_BACKEND_URL"].rstrip("/")
ADMIN_TOKEN = os.environ["TEST_ADMIN_SESSION_TOKEN"]
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"

RUN = uuid.uuid4().hex[:10]
V1, V2 = f"testvis_{RUN}_a", f"testvis_{RUN}_b"
S1, S2, S3 = f"testsess_{RUN}_1", f"testsess_{RUN}_2", f"testsess_{RUN}_3"


def _db() -> pymongo.database.Database:
    return pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]


def _admin_headers() -> dict:
    return {"Authorization": f"Bearer {ADMIN_TOKEN}"}


@pytest.fixture(scope="module")
def api() -> requests.Session:
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json", "User-Agent": BROWSER_UA})
    yield s
    _db().page_views.delete_many({"visitor_id": {"$regex": f"^testvis_{RUN}"}})


def _track(api: requests.Session, visitor: str, session: str, path: str, referrer: str = "", **kw: object) -> requests.Response:
    return api.post(f"{BASE_URL}/api/track",
                    json={"visitor_id": visitor, "session_id": session, "path": path,
                          "referrer": referrer}, **kw)


class TestTrackEndpoint:
    def test_track_records_view(self, api: requests.Session) -> None:
        r = _track(api, V1, S1, "/")
        assert r.status_code == 200, r.text
        doc = _db().page_views.find_one({"visitor_id": V1, "path": "/"})
        assert doc
        assert doc["session_id"] == S1
        assert not doc["product_id"]
        assert doc.get("day") and isinstance(doc.get("hour"), int)

    def test_track_extracts_product_id(self, api: requests.Session) -> None:
        r = _track(api, V1, S1, "/product/abc-123")
        assert r.status_code == 200
        doc = _db().page_views.find_one({"visitor_id": V1, "path": "/product/abc-123"})
        assert doc["product_id"] == "abc-123"

    def test_track_invalid_payload_400(self, api: requests.Session) -> None:
        r = _track(api, "", "", "no-slash")
        assert r.status_code == 400

    def test_track_ignores_admin_paths(self, api: requests.Session) -> None:
        r = _track(api, V1, S1, "/admin?tab=orders")
        assert r.status_code == 200
        assert not _db().page_views.find_one({"visitor_id": V1, "path": {"$regex": "^/admin"}})

    def test_track_ignores_bot_user_agents(self, api: requests.Session) -> None:
        r = requests.post(f"{BASE_URL}/api/track",
                          json={"visitor_id": f"testvis_{RUN}_bot", "session_id": "s", "path": "/"},
                          headers={"User-Agent": "Googlebot/2.1"}, timeout=15)
        assert r.status_code == 200
        assert not _db().page_views.find_one({"visitor_id": f"testvis_{RUN}_bot"})

    def test_track_classifies_referrer_source(self, api: requests.Session) -> None:
        _track(api, V1, S1, "/bundles", referrer="https://www.google.com/search?q=peptides")
        doc = _db().page_views.find_one({"visitor_id": V1, "path": "/bundles"})
        assert doc["source"] == "Google"
        _track(api, V1, S1, "/research", referrer="https://blog.partner-site.io/post/1")
        doc = _db().page_views.find_one({"visitor_id": V1, "path": "/research"})
        assert doc["source"] == "blog.partner-site.io"

    def test_track_empty_referrer_is_unsourced(self, api: requests.Session) -> None:
        doc = _db().page_views.find_one({"visitor_id": V1, "path": "/"})
        assert not doc["source"]


class TestAdminAnalytics:
    @pytest.fixture(scope="class", autouse=True)
    def seed_traffic(self, api: requests.Session) -> None:
        # V1/S2: 2-page session from Google (not a bounce). V2/S3: 1-page direct session (bounce).
        _track(api, V1, S2, "/lab-results", referrer="https://www.google.com/")
        _track(api, V1, S2, "/calculator")
        _track(api, V2, S3, "/calculator")

    def test_requires_admin(self, api: requests.Session) -> None:
        assert api.get(f"{BASE_URL}/api/admin/analytics").status_code == 401

    def test_shape_and_series(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/admin/analytics?days=7", headers=_admin_headers())
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["days"] == 7
        assert len(d["daily"]) == 7
        assert len(d["hourly"]) == 24

    def test_totals_keys_present(self, api: requests.Session) -> None:
        d = api.get(f"{BASE_URL}/api/admin/analytics?days=7", headers=_admin_headers()).json()
        for key in ("visitors", "views", "sessions", "bounce_rate", "avg_session_seconds",
                    "avg_pages_per_session", "orders", "conversion_rate"):
            assert key in d["totals"]

    def test_views_match_daily_sum(self, api: requests.Session) -> None:
        d = api.get(f"{BASE_URL}/api/admin/analytics?days=7", headers=_admin_headers()).json()
        assert d["totals"]["views"] == sum(x["views"] for x in d["daily"])

    def test_conversion_rate_bounds(self, api: requests.Session) -> None:
        d = api.get(f"{BASE_URL}/api/admin/analytics?days=7", headers=_admin_headers()).json()
        conv = d["totals"]["conversion_rate"]
        assert not conv or (isinstance(conv, (int, float)) and 0 <= conv <= 100)
        assert d["totals"]["orders"] >= 0

    def test_sources_breakdown(self, api: requests.Session) -> None:
        d = api.get(f"{BASE_URL}/api/admin/analytics?days=7", headers=_admin_headers()).json()
        assert isinstance(d["sources"], list)
        labels = {s["source"]: s for s in d["sources"]}
        assert "Google" in labels
        assert labels["Google"]["sessions"] >= 1
        assert "Direct" in labels
        for s in d["sources"]:
            assert 0 <= s["pct"] <= 100

    def test_totals_include_seeded_traffic(self, api: requests.Session) -> None:
        d = api.get(f"{BASE_URL}/api/admin/analytics?days=7", headers=_admin_headers()).json()
        assert d["totals"]["visitors"] >= 2
        assert d["totals"]["views"] >= 5
        assert d["totals"]["sessions"] >= 3
        assert 0 <= d["totals"]["bounce_rate"] <= 100
        paths = {p["path"] for p in d["top_pages"]}
        assert "/calculator" in paths
        calc = next(p for p in d["top_pages"] if p["path"] == "/calculator")
        assert calc["views"] >= 2
        assert calc["visitors"] >= 2

    def test_days_clamped(self, api: requests.Session) -> None:
        d = api.get(f"{BASE_URL}/api/admin/analytics?days=9999", headers=_admin_headers()).json()
        assert d["days"] == 365
        d = api.get(f"{BASE_URL}/api/admin/analytics?days=0", headers=_admin_headers()).json()
        assert d["days"] == 1

    def test_top_products_structure(self, api: requests.Session) -> None:
        prod = _db().products.find_one({}, {"_id": 0, "id": 1, "name": 1})
        _track(api, V2, S3, f"/product/{prod['id']}")
        d = api.get(f"{BASE_URL}/api/admin/analytics?days=7", headers=_admin_headers()).json()
        row = next((p for p in d["top_products"] if p["product_id"] == prod["id"]), None)
        assert row
        assert row["name"] == prod["name"]
        assert row["views"] >= 1
        assert isinstance(row["units_sold"], int)
