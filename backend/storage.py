import os
from collections.abc import Callable
from pathlib import Path
import requests
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

STORAGE_URL = "https://integrations.emergentagent.com/objstore/api/v1/storage"
EMERGENT_KEY = os.environ.get("EMERGENT_LLM_KEY")
APP_NAME = "eternal-biolabs"
MIME_TYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
              "gif": "image/gif", "webp": "image/webp", "pdf": "application/pdf"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
_state: dict[str, str | None] = {"key": None}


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
    return resp.json()


def get_object(path: str) -> tuple[bytes, str]:
    resp = _with_fresh_key_on_403(lambda key: requests.get(
        f"{STORAGE_URL}/objects/{path}", headers={"X-Storage-Key": key}, timeout=60))
    return resp.content, resp.headers.get("Content-Type", "application/octet-stream")
