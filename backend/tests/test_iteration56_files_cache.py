"""Iteration 56 — /api/files resilience (root cause of intermittent dead bundle images):
   * server-side LRU byte cache in storage.py so a 33-image bundles page hits the object store once per file
   * ETag / If-None-Match → 304, Cache-Control with stale-while-revalidate
   * one retry on object-store timeouts / 5xx; 502 (not 404) when the store is down but the file exists
   * Bundles API shape still correct (pricing, availability, component details)
"""
from __future__ import annotations

import concurrent.futures
import re
import sys
import time

import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/backend/.env")
sys.path.insert(0, "/app/backend")

with open("/app/frontend/.env") as fh:
    _m = re.search(r"REACT_APP_BACKEND_URL=(\S+)", fh.read())
BASE = _m.group(1).rstrip("/")
API = f"{BASE}/api"


@pytest.fixture(scope="module")
def image_path() -> str:
    products = requests.get(f"{API}/products", timeout=15).json()
    rel = next(p["image_url"] for p in products if (p.get("image_url") or "").startswith("/api/files/"))
    return rel[len("/api/files/"):]


class TestServeFileCaching:
    def test_etag_header_present(self, image_path: str) -> None:
        r1 = requests.get(f"{API}/files/{image_path}", timeout=60)
        assert r1.status_code == 200
        assert r1.headers["Content-Type"].startswith("image/")
        etag = r1.headers.get("ETag", "")
        assert etag.startswith('"')
        assert etag.endswith('"')

    def test_app_sends_long_lived_cache_control(self, image_path: str) -> None:
        # The preview ingress rewrites Cache-Control to no-store; production (Cloudflare) honours ours — assert at the app itself
        local = requests.get(f"http://localhost:8001/api/files/{image_path}", timeout=60)
        public = requests.get(f"{API}/files/{image_path}", timeout=60)
        assert "stale-while-revalidate" in local.headers["Cache-Control"]
        assert "max-age=86400" in local.headers["Cache-Control"]
        assert local.headers["ETag"] == public.headers["ETag"]

    def test_if_none_match_returns_304_then_full_body_again(self, image_path: str) -> None:
        r1 = requests.get(f"{API}/files/{image_path}", timeout=60)
        etag = r1.headers["ETag"]
        r2 = requests.get(f"{API}/files/{image_path}", headers={"If-None-Match": etag}, timeout=30)
        assert r2.status_code == 304
        assert r2.content == b""
        assert r2.headers.get("ETag") == etag
        r3 = requests.get(f"{API}/files/{image_path}", timeout=30)
        assert r3.status_code == 200
        assert r3.headers["ETag"] == etag
        assert r3.content == r1.content

    def test_warm_reads_are_fast_and_concurrency_safe(self, image_path: str) -> None:
        requests.get(f"{API}/files/{image_path}", timeout=60)  # warm
        t0 = time.time()
        with concurrent.futures.ThreadPoolExecutor(12) as ex:
            codes = list(ex.map(lambda _: requests.get(f"{API}/files/{image_path}", timeout=30).status_code, range(24)))
        assert codes == [200] * 24
        assert time.time() - t0 < 20

    def test_all_catalog_images_resolve_in_a_burst(self) -> None:
        """The bundles page fires every image at once — none may fail once the cache is warm."""
        products = requests.get(f"{API}/products", timeout=15).json()
        urls = sorted({BASE + p["image_url"] for p in products if (p.get("image_url") or "").startswith("/api/files/")})
        assert urls

        def fetch(u: str) -> int:
            return requests.get(u, timeout=60).status_code
        with concurrent.futures.ThreadPoolExecutor(8) as ex:
            list(ex.map(fetch, urls))  # warm (may be slow the first time)
        with concurrent.futures.ThreadPoolExecutor(12) as ex:
            codes = list(ex.map(fetch, urls))
        assert all(c == 200 for c in codes), codes

    def test_unknown_file_404(self) -> None:
        assert requests.get(f"{API}/files/eternal-biolabs/products/does-not-exist.png", timeout=15).status_code == 404


@pytest.fixture
def fake_store(monkeypatch: pytest.MonkeyPatch) -> tuple[object, list[str]]:
    """storage module with a fake object store (content = path × 100) and a tiny 1500-byte cache."""
    import storage
    calls: list[str] = []

    def fake_get(path: str) -> tuple[bytes, str]:
        calls.append(path)
        return path.encode() * 100, "image/png"
    monkeypatch.setattr(storage, "get_object", fake_get)
    monkeypatch.setattr(storage, "FILE_CACHE_LIMIT", 1500)
    monkeypatch.setattr(storage, "_cache", storage.OrderedDict())
    monkeypatch.setattr(storage, "_cache_bytes", [0])
    return storage, calls


class TestStorageCacheUnit:
    def test_second_read_served_from_cache(self, fake_store: tuple[object, list[str]]) -> None:
        storage, calls = fake_store
        d1, ct, e1 = storage.cached_get_object("aaa")  # 300 bytes
        assert d1 == b"aaa" * 100
        assert ct == "image/png"
        assert len(e1) == 32
        assert storage.cached_get_object("aaa")[2] == e1
        assert calls == ["aaa"], "second read must not hit the store"

    def test_lru_evicts_least_recently_used_when_over_limit(self, fake_store: tuple[object, list[str]]) -> None:
        storage, calls = fake_store
        for path in ("aaa", "bbbb", "ccccc"):  # 300 + 400 + 500 = 1200 bytes
            storage.cached_get_object(path)
        storage.cached_get_object("dddddd")  # +600 → 1800 > 1500 → evicts the least recently used ("aaa")
        stats = storage.cache_stats()
        assert stats["entries"] == 3
        assert stats["bytes"] == 1500
        assert "aaa" not in storage._cache
        storage.cached_get_object("aaa")
        assert calls.count("aaa") == 2

    def test_invalidate_forces_refetch(self, fake_store: tuple[object, list[str]]) -> None:
        storage, calls = fake_store
        storage.cached_get_object("bbbb")
        storage.invalidate_cached_object("bbbb")
        assert "bbbb" not in storage._cache
        storage.cached_get_object("bbbb")
        assert calls.count("bbbb") == 2


class _Resp:
    def __init__(self, status: int) -> None:
        self.status_code = status
        self.content = b"ok"
        self.headers = {"Content-Type": "image/png"}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            err = requests.HTTPError(f"{self.status_code}")
            err.response = self  # type: ignore[assignment]
            raise err


class TestStorageRetry:
    def test_transient_connection_error_is_retried_once(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import storage
        attempts: list[int] = []

        def flaky(send: object) -> _Resp:
            attempts.append(1)
            if len(attempts) == 1:
                raise requests.ConnectionError("blip")
            return _Resp(200)
        monkeypatch.setattr(storage, "_with_fresh_key_on_403", flaky)
        assert storage.get_object("x") == (b"ok", "image/png")
        assert len(attempts) == 2

    def test_404_is_not_retried(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import storage
        attempts: list[int] = []

        def missing(send: object) -> _Resp:
            attempts.append(1)
            _Resp(404).raise_for_status()
            return _Resp(404)
        monkeypatch.setattr(storage, "_with_fresh_key_on_403", missing)
        with pytest.raises(requests.HTTPError):
            storage.get_object("y")
        assert len(attempts) == 1, "a 404 must not be retried"


def _expected_bundle_price(b: dict, total: float) -> float:
    if b["pricing_mode"] == "percent":
        return round(total * (1 - b["percent_off"] / 100), 2)
    return round(b["fixed_price"], 2)


def _components_in_stock(b: dict) -> bool:
    return all(c["in_stock"] and c["stock_quantity"] >= c["quantity"] for c in b["components_detail"])


class TestBundlesApi:
    @pytest.fixture(scope="class")
    def bundles(self) -> list[dict]:
        r = requests.get(f"{API}/bundles", timeout=15)
        assert r.status_code == 200
        return r.json()

    def test_only_active_bundles_with_full_component_details(self, bundles: list[dict]) -> None:
        for b in bundles:
            assert b["is_active"]
            assert len(b["components_detail"]) == len(b["components"]) or not b["available"]
            for c in b["components_detail"]:
                assert {"id", "name", "dosage", "price", "image_url", "quantity"} <= set(c)

    def test_pricing_math(self, bundles: list[dict]) -> None:
        for b in bundles:
            total = round(sum(c["price"] * c["quantity"] for c in b["components_detail"]), 2)
            assert b["components_total"] == total
            assert b["bundle_price"] == _expected_bundle_price(b, total)
            assert b["savings"] == round(max(0.0, total - b["bundle_price"]), 2)

    def test_availability_reflects_component_stock(self, bundles: list[dict]) -> None:
        for b in bundles:
            assert not b["available"] or _components_in_stock(b)
