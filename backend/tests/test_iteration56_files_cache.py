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
    def test_etag_and_304_revalidation(self, image_path: str) -> None:
        r1 = requests.get(f"{API}/files/{image_path}", timeout=60)
        assert r1.status_code == 200 and r1.headers["Content-Type"].startswith("image/")
        etag = r1.headers.get("ETag")
        assert etag and etag.startswith('"') and etag.endswith('"')
        # The preview ingress rewrites Cache-Control to no-store; production (Cloudflare) honours ours — assert at the app itself
        local = requests.get(f"http://localhost:8001/api/files/{image_path}", timeout=60)
        assert "stale-while-revalidate" in local.headers["Cache-Control"] and "max-age=86400" in local.headers["Cache-Control"]
        assert local.headers["ETag"] == etag
        r2 = requests.get(f"{API}/files/{image_path}", headers={"If-None-Match": etag}, timeout=30)
        assert r2.status_code == 304 and r2.content == b"" and r2.headers.get("ETag") == etag
        r3 = requests.get(f"{API}/files/{image_path}", timeout=30)
        assert r3.status_code == 200 and r3.headers["ETag"] == etag and r3.content == r1.content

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


class TestStorageCacheUnit:
    def test_lru_eviction_invalidation_and_retry(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import storage
        calls: list[str] = []

        def fake_get(path: str) -> tuple[bytes, str]:
            calls.append(path)
            return path.encode() * 100, "image/png"
        monkeypatch.setattr(storage, "get_object", fake_get)
        monkeypatch.setattr(storage, "FILE_CACHE_LIMIT", 1500)
        monkeypatch.setattr(storage, "_cache", storage.OrderedDict())
        monkeypatch.setattr(storage, "_cache_bytes", [0])

        d1, ct, e1 = storage.cached_get_object("aaa")  # 300 bytes
        assert d1 == b"aaa" * 100 and ct == "image/png" and len(e1) == 32
        assert storage.cached_get_object("aaa")[2] == e1 and calls == ["aaa"], "second read served from cache"
        storage.cached_get_object("bbbb")  # 400 → total 700
        storage.cached_get_object("ccccc")  # 500 → total 1200
        storage.cached_get_object("dddddd")  # 600 → 1800 > 1500 → evicts the least recently used ("aaa")
        stats = storage.cache_stats()
        assert stats["entries"] == 3 and stats["bytes"] == 1500 and "aaa" not in storage._cache
        storage.cached_get_object("aaa")
        assert calls.count("aaa") == 2
        storage.invalidate_cached_object("bbbb")
        assert "bbbb" not in storage._cache
        storage.cached_get_object("bbbb")
        assert calls.count("bbbb") == 2

    def test_retry_only_on_transient_errors(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import storage
        attempts: list[int] = []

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

        def flaky(send: object) -> _Resp:
            attempts.append(1)
            if len(attempts) == 1:
                raise requests.ConnectionError("blip")
            return _Resp(200)
        monkeypatch.setattr(storage, "_with_fresh_key_on_403", flaky)
        assert storage.get_object("x") == (b"ok", "image/png") and len(attempts) == 2

        attempts.clear()

        def missing(send: object) -> _Resp:
            attempts.append(1)
            _Resp(404).raise_for_status()
            return _Resp(404)
        monkeypatch.setattr(storage, "_with_fresh_key_on_403", missing)
        with pytest.raises(requests.HTTPError):
            storage.get_object("y")
        assert len(attempts) == 1, "a 404 must not be retried"


class TestBundlesApi:
    def test_public_bundles_shape(self) -> None:
        r = requests.get(f"{API}/bundles", timeout=15)
        assert r.status_code == 200
        for b in r.json():
            assert b["is_active"] is True
            assert len(b["components_detail"]) == len(b["components"]) or b["available"] is False
            for c in b["components_detail"]:
                assert {"id", "name", "dosage", "price", "image_url", "quantity"} <= set(c)
            total = round(sum(c["price"] * c["quantity"] for c in b["components_detail"]), 2)
            assert b["components_total"] == total
            if b["pricing_mode"] == "percent":
                assert b["bundle_price"] == round(total * (1 - b["percent_off"] / 100), 2)
            else:
                assert b["bundle_price"] == round(b["fixed_price"], 2)
            assert b["savings"] == round(max(0.0, total - b["bundle_price"]), 2)
            assert b["available"] is False or all(c["in_stock"] and c["stock_quantity"] >= c["quantity"] for c in b["components_detail"])
