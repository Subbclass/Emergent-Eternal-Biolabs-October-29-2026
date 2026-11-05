import hashlib
import os
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from threading import Lock

import requests
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

STORAGE_URL = "https://integrations.emergentagent.com/objstore/api/v1/storage"
# Dedicated storage key first (keeps the image namespace stable if the universal LLM key is ever rotated again).
EMERGENT_KEY = os.environ.get("STORAGE_EMERGENT_KEY") or os.environ.get("EMERGENT_LLM_KEY")
APP_NAME = "eternal-biolabs"
MIME_TYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
              "gif": "image/gif", "webp": "image/webp", "pdf": "application/pdf"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
FILE_CACHE_LIMIT = 64 * 1024 * 1024
_state: dict[str, str | None] = {"key": None}
_cache: OrderedDict[str, tuple[bytes, str, str]] = OrderedDict()
_cache_lock = Lock()
_cache_bytes = [0]


def init_storage() -> str:
    if _state["key"]:
        return _state["key"]
    resp = requests.post(f"{STORAGE_URL}/init", json={"emergent_key": EMERGENT_KEY}, timeout=30)
    resp.raise_for_status()
    _state["key"] = resp.json()["storage_key"]
    return _state["key"]


def _with_fresh_key_on_403(send: Callable[[str], requests.Response]) -> requests.Response:
    resp = send(init_storage())
    if resp.status_code == 403:
        _state["key"] = None
        resp = send(init_storage())
    resp.raise_for_status()
    return resp


def put_object(path: str, data: bytes, content_type: str) -> dict:
    resp = _with_fresh_key_on_403(lambda key: requests.put(
        f"{STORAGE_URL}/objects/{path}", headers={"X-Storage-Key": key, "Content-Type": content_type},
        data=data, timeout=120))
    invalidate_cached_object(path)
    return resp.json()


def _retryable(e: Exception) -> bool:
    status = getattr(getattr(e, "response", None), "status_code", None)
    return not isinstance(status, int) or status >= 500


def get_object(path: str) -> tuple[bytes, str]:
    """One retry on timeouts / connection errors / 5xx so a single object-store hiccup doesn't become a dead image."""
    for attempt in range(2):
        try:
            resp = _with_fresh_key_on_403(lambda key: requests.get(
                f"{STORAGE_URL}/objects/{path}", headers={"X-Storage-Key": key}, timeout=60))
            return resp.content, resp.headers.get("Content-Type", "application/octet-stream")
        except requests.RequestException as e:
            if attempt == 1 or not _retryable(e):
                raise
    raise RuntimeError("unreachable")


def _cache_store(path: str, data: bytes, content_type: str) -> str:
    etag = hashlib.blake2b(data, digest_size=16).hexdigest()
    with _cache_lock:
        if path in _cache:
            _cache_bytes[0] -= len(_cache.pop(path)[0])
        _cache[path] = (data, content_type, etag)
        _cache_bytes[0] += len(data)
        while _cache_bytes[0] > FILE_CACHE_LIMIT and _cache:
            _, (old, _, _) = _cache.popitem(last=False)
            _cache_bytes[0] -= len(old)
    return etag


def cached_get_object(path: str) -> tuple[bytes, str, str]:
    """LRU-cached read (bytes, content_type, etag): product/bundle images are fetched from the store once, not per page view."""
    with _cache_lock:
        hit = _cache.get(path)
        if hit:
            _cache.move_to_end(path)
            return hit
    data, content_type = get_object(path)
    return data, content_type, _cache_store(path, data, content_type)


def invalidate_cached_object(path: str) -> None:
    with _cache_lock:
        hit = _cache.pop(path, None)
        if hit:
            _cache_bytes[0] -= len(hit[0])


def cache_stats() -> dict:
    with _cache_lock:
        return {"entries": len(_cache), "bytes": _cache_bytes[0], "limit": FILE_CACHE_LIMIT}
