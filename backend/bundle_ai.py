"""AI Stack Kit — composes a bundle hero image from the component vials' photos and writes a short research-stack blurb.
Ported from the Velixir sister store; prompts adapted to the Eternal Biolabs warm editorial lab look."""
import asyncio
import base64
import ipaddress
import os
import re
import socket
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests
from emergentintegrations.llm.chat import ImageContent, LlmChat, UserMessage

from core import db, logger
from storage import APP_NAME, get_object, put_object

IMAGE_PROMPT = (
    "Compose the peptide vials from the reference photos into ONE premium 16:9 e-commerce hero image, shot in the EXACT "
    "same studio as the reference photos: pure white seamless background, glossy white reflective floor that shows a soft, "
    "fading mirror reflection of each vial beneath it, clean high-key diffused studio lighting, silver crimp caps, camera "
    "straight on at label height. No stone, marble, wood or fabric surfaces, no texture, no colour cast, no props, no shadows "
    "other than the reflection. Show exactly {count} vial(s), one per reference photo, never duplicated, standing upright "
    "side by side as a curated stack. Keep each vial's label EXACTLY as in its reference photo: same text, colours, layout "
    "and logo; do not invent, rewrite or blur any label text. Do not add any other text, watermarks, humans or hands. "
    "Photorealistic, high-end product photography. Stack name for mood only (do not render it): {name}."
)

DESC_SYSTEM = (
    "You write copy for Eternal Biolabs, a Canadian supplier of research peptides sold strictly for laboratory research use. "
    "Write 2-3 sentences, max 60 words, plain text only (no markdown, no lists, no quotes, no emojis), explaining "
    "why this combination of compounds works well together as a research stack. Premium, precise, scientific tone — "
    "use 'studied for' / 'researched for' phrasing. Never imply human use, consumption, dosing, injection, treatment, "
    "or health benefits for people. Never mention prices or discounts."
)
IMAGE_MODEL = ("gemini", "gemini-3.1-flash-image-preview")
TEXT_MODEL = ("openai", "gpt-5.4-mini")


def _assert_public_http_url(url: str) -> None:
    """Reference photos may only come from public https hosts (never loopback/private/link-local)."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Product image URL must be https")
    for info in socket.getaddrinfo(parsed.hostname, None):
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError("Product image URL points to a non-public address")


async def _load_product_image(image_url: str) -> bytes:
    if image_url.startswith("/api/files/"):
        data, _ = await asyncio.to_thread(get_object, image_url[len("/api/files/"):].split("?")[0])
        return data
    await asyncio.to_thread(_assert_public_http_url, image_url)
    resp = await asyncio.to_thread(requests.get, image_url, timeout=30, allow_redirects=False)
    resp.raise_for_status()
    return resp.content


async def _store_generated_image(name: str, image: dict) -> str:
    mime = image.get("mime_type") or "image/png"
    ext = "jpg" if "jpeg" in mime else "webp" if "webp" in mime else "png"
    data = base64.b64decode(image["data"])
    path = f"{APP_NAME}/bundles/{uuid.uuid4().hex}.{ext}"
    result = await asyncio.to_thread(put_object, path, data, mime)
    now = datetime.now(timezone.utc).isoformat()
    await db.files.update_one(
        {"storage_path": path},
        {"$set": {"original_filename": f"{name}.{ext}", "content_type": mime,
                  "size": result.get("size", len(data)), "is_deleted": False, "updated_at": now},
         "$setOnInsert": {"id": str(uuid.uuid4()), "created_at": now}},
        upsert=True)
    return f"/api/files/{path}"


async def _generate_image(name: str, products: list) -> str:
    urls = list(dict.fromkeys(p["image_url"] for p in products if p.get("image_url")))[:4]
    if not urls:
        raise ValueError("No product photos to reference")
    refs = await asyncio.gather(*[_load_product_image(u) for u in urls])
    chat = LlmChat(api_key=os.environ["EMERGENT_LLM_KEY"], session_id=f"bundle-img-{uuid.uuid4().hex}",
                   system_message="You are a world-class product photographer and retoucher.")
    chat.with_model(*IMAGE_MODEL).with_params(modalities=["image", "text"])
    msg = UserMessage(text=IMAGE_PROMPT.format(name=name, count=len(refs)),
                      file_contents=[ImageContent(base64.b64encode(r).decode()) for r in refs])
    _, images = await chat.send_message_multimodal_response(msg)
    if not images:
        raise ValueError("Model returned no image")
    return await _store_generated_image(name, images[0])


async def _generate_description(name: str, products: list) -> str:
    lines = "\n".join(
        f"- {p['quantity']}x {p['name']} {p.get('dosage', '')} ({p.get('category', '')}): {p.get('description', '')}"
        for p in products)
    chat = LlmChat(api_key=os.environ["EMERGENT_LLM_KEY"], session_id=f"bundle-desc-{uuid.uuid4().hex}",
                   system_message=DESC_SYSTEM).with_model(*TEXT_MODEL)
    text = await chat.send_message(UserMessage(text=f"Stack name: {name}\nComponents:\n{lines}"))
    return " ".join(str(text).split()).strip('"')


async def _resolve_products(components: list) -> list:
    products = []
    for c in components:
        p = await db.products.find_one({"id": c["product_id"]},
                                       {"_id": 0, "name": 1, "dosage": 1, "category": 1, "description": 1, "image_url": 1})
        if p:
            products.append({**p, "quantity": max(1, int(c.get("quantity", 1)))})
    if not products:
        raise LookupError("None of the selected products were found")
    return products


async def _with_retry(factory, what: str, attempts: int = 3):
    """The universal key allows no parallel requests: on 429/rate-limit, back off and try again."""
    for attempt in range(attempts):
        try:
            return await factory()
        except Exception as e:  # noqa: BLE001 — provider SDKs raise many classes; we only inspect the message
            if attempt == attempts - 1 or not any(m in str(e) for m in ("429", "RateLimit", "concurrent_request_limit")):
                raise
            delay = 3 * (attempt + 1)
            logger.warning(f"Bundle AI {what} rate-limited, retrying in {delay}s")
            await asyncio.sleep(delay)
    return None


async def generate_stack_kit(name: str, components: list, want_description: bool = True) -> dict:
    """Returns {image_url, description, errors}; raises ValueError if everything requested fails.
    Steps run one after another on purpose — the universal key rejects concurrent requests (429)."""
    products = await _resolve_products(components)
    steps = [("image", lambda: _generate_image(name, products))]
    if want_description:
        steps.append(("description", lambda: _generate_description(name, products)))
    results, errors = {}, {}
    for key, factory in steps:
        try:
            results[key] = await _with_retry(factory, key)
        except Exception as e:  # noqa: BLE001 — one failed step must not hide the other's result
            logger.error(f"Bundle AI {key} failed for '{name}': {e}")
            errors[key] = str(e)[:200]
    if len(errors) == len(steps):
        raise ValueError("Generation failed" if len(steps) == 1 else "Both image and description generation failed")
    return {"image_url": results.get("image"), "description": results.get("description"), "errors": errors}


_MISSING_IMAGE = {"$or": [{"image_url": None}, {"image_url": ""}, {"image_url": {"$exists": False}}]}
_job: dict = {"running": False, "total": 0, "done": 0, "results": [], "started_at": None, "finished_at": None, "scope": "missing"}


def bulk_job_status() -> dict:
    return {**_job, "results": list(_job["results"])}


async def count_bundles_missing_image() -> int:
    return await db.bundles.count_documents(_MISSING_IMAGE)


async def retire_file_if_unused(url: str) -> None:
    """Soft-delete a stored /api/files object once no bundle or product still points at it."""
    if not (url or "").startswith("/api/files/"):
        return
    path = url[len("/api/files/"):].split("?")[0]
    rx = {"$regex": f"^/api/files/{re.escape(path)}"}
    if not (await db.bundles.count_documents({"image_url": rx}, limit=1) or await db.products.count_documents({"image_url": rx}, limit=1)):
        await db.files.update_one({"storage_path": path}, {"$set": {"is_deleted": True}})


async def start_bulk_kits(all_bundles: bool = False) -> dict:
    """Kick off hero generation for every bundle without an image — or every bundle when all_bundles (re-shoot).
    Descriptions are only filled where blank."""
    if _job["running"]:
        raise RuntimeError("A bulk generation is already running")
    query = {} if all_bundles else _MISSING_IMAGE
    bundles = await db.bundles.find(query, {"_id": 0, "id": 1, "name": 1, "components": 1, "description": 1, "image_url": 1}).to_list(200)
    _job.update(running=bool(bundles), total=len(bundles), done=0, results=[], scope="all" if all_bundles else "missing",
                started_at=datetime.now(timezone.utc).isoformat(), finished_at=None if bundles else datetime.now(timezone.utc).isoformat())
    if bundles:
        asyncio.create_task(_run_bulk(bundles))
    return bulk_job_status()


async def _bulk_one(bundle: dict) -> None:
    entry = {"id": bundle["id"], "name": bundle["name"], "ok": False, "error": None}
    try:
        kit = await generate_stack_kit(bundle["name"], bundle.get("components") or [],
                                       want_description=not (bundle.get("description") or "").strip())
        update = {k: v for k, v in (("image_url", kit["image_url"]), ("description", kit["description"])) if v}
        if update:
            await db.bundles.update_one({"id": bundle["id"]}, {"$set": update})
        if kit["image_url"] and bundle.get("image_url"):
            await retire_file_if_unused(bundle["image_url"])
        entry.update(ok=bool(kit["image_url"]), error=kit["errors"].get("image"))
    except Exception as e:  # noqa: BLE001 — one bad bundle must not stop the batch
        entry["error"] = str(e)[:200]
    finally:
        _job["results"].append(entry)
        _job["done"] += 1


async def _run_bulk(bundles: list) -> None:
    try:
        for bundle in bundles:  # strictly sequential: the universal key allows one in-flight request
            await _bulk_one(bundle)
    finally:
        _job.update(running=False, finished_at=datetime.now(timezone.utc).isoformat())
        ok = sum(1 for r in _job["results"] if r["ok"])
        logger.info(f"Bulk bundle kits finished: {ok}/{len(bundles)} images generated")
