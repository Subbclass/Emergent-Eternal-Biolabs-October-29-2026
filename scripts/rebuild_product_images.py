"""Rebuild every live product photo in the approved "white granite" style and publish a manifest the backend migrates from.

- Source of truth for the product set + reference photos: the live store (public API + image URLs).
- Output: scripts/output/vials_v2/<slug>.jpg, uploaded to object storage at eternal-biolabs/products-v2/<slug>.jpg,
  and backend/product_images_v2.json (name, dosage, slug, path, size) consumed by product_images.migrate_product_images_v2().
Resumable: slugs already in the manifest are skipped. Run: python scripts/rebuild_product_images.py [--source URL]
"""
import asyncio
import base64
import json
import os
import re
import sys
import uuid
from pathlib import Path

import requests
from dotenv import load_dotenv
from emergentintegrations.llm.chat import ImageContent, LlmChat, UserMessage

sys.path.insert(0, "/app/scripts")
from image_style_samples import STYLES  # noqa: E402

load_dotenv("/app/backend/.env")

STYLE = "white_granite"
OUT = Path("/app/scripts/output/vials_v2")
MANIFEST = Path("/app/backend/product_images_v2.json")
STORAGE_URL = "https://integrations.emergentagent.com/objstore/api/v1/storage"
SOURCE = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--source=")), "https://eternalbiolabs.ca")


def slugify(p: dict) -> str:
    return re.sub(r"[^a-z0-9]+", "-", f"{p['name']} {p.get('dosage', '')}".lower()).strip("-")


def storage_key() -> str:
    key = os.environ.get("STORAGE_EMERGENT_KEY") or os.environ["EMERGENT_LLM_KEY"]
    return requests.post(f"{STORAGE_URL}/init", json={"emergent_key": key}, timeout=30).json()["storage_key"]


async def render(reference: bytes, label: str) -> bytes:
    chat = LlmChat(api_key=os.environ["EMERGENT_LLM_KEY"], session_id=f"v2-{uuid.uuid4().hex}",
                   system_message="You are a world-class product photographer and retoucher.")
    chat.with_model("gemini", "gemini-3.1-flash-image-preview").with_params(modalities=["image", "text"])
    msg = UserMessage(text=STYLES[STYLE] + f" Product for context only (do not add text): {label}.",
                      file_contents=[ImageContent(base64.b64encode(reference).decode())])
    _, images = await chat.send_message_multimodal_response(msg)
    if not images:
        raise RuntimeError("no image returned")
    return base64.b64decode(images[0]["data"])


async def render_with_retry(reference: bytes, label: str) -> bytes:
    for attempt in range(4):
        try:
            return await render(reference, label)
        except Exception as e:  # noqa: BLE001
            if attempt == 3:
                raise
            print(f"   retry {attempt + 1}: {str(e)[:100]}", flush=True)
            await asyncio.sleep(6 * (attempt + 1))
    raise RuntimeError("unreachable")


async def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else []
    done = {m["slug"] for m in manifest}
    products = requests.get(f"{SOURCE}/api/products", timeout=30).json()
    key = storage_key()
    print(f"{len(products)} products, {len(done)} already rebuilt", flush=True)
    for p in sorted(products, key=slugify):
        slug = slugify(p)
        if slug in done:
            continue
        ref_url = p["image_url"] if p["image_url"].startswith("http") else SOURCE + p["image_url"]
        ref = requests.get(ref_url, timeout=60)
        ref.raise_for_status()
        data = await render_with_retry(ref.content, f"{p['name']} {p.get('dosage', '')}".strip())
        (OUT / f"{slug}.jpg").write_bytes(data)
        path = f"eternal-biolabs/products-v2/{slug}.jpg"
        r = requests.put(f"{STORAGE_URL}/objects/{path}", headers={"X-Storage-Key": key, "Content-Type": "image/jpeg"}, data=data, timeout=120)
        r.raise_for_status()
        manifest.append({"name": p["name"], "dosage": p.get("dosage", ""), "slug": slug, "path": path,
                         "size": len(data), "content_type": "image/jpeg", "previous_image_url": p["image_url"]})
        MANIFEST.write_text(json.dumps(manifest, indent=1))
        print(f"ok {slug} ({len(data) // 1024}KB)", flush=True)
    print("done", len(manifest), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
