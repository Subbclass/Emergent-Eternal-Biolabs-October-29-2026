"""AI Stack Kit — composes a bundle hero image from the component vials' photos and writes a short research-stack blurb.
Ported from the Velixir sister store; prompts adapted to the Eternal Biolabs warm editorial lab look."""
import asyncio
import base64
import os
import uuid
from datetime import datetime, timezone

import requests
from emergentintegrations.llm.chat import ImageContent, LlmChat, UserMessage

from core import db, logger
from storage import APP_NAME, get_object, put_object

IMAGE_PROMPT = (
    "Compose the peptide vials from the reference photos into ONE premium 16:9 e-commerce hero image. "
    "Warm off-white studio backdrop (soft cream, like fine paper), gentle natural daylight from the upper left, "
    "subtle soft shadows on a light matte stone surface, a faint warm-taupe gradient at the edges. "
    "Show exactly {count} vial(s), one per reference photo, never duplicated, standing upright and grouped as a curated stack. "
    "Keep each vial's label EXACTLY as in its reference photo: same text, colours, layout and logo; do not invent, "
    "rewrite or blur any label text. Do not add any other text, watermarks, humans or hands. "
    "Photorealistic, high-end editorial product photography. Stack name for mood only (do not render it): {name}."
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


async def _load_product_image(image_url: str) -> bytes:
    if image_url.startswith("/api/files/"):
        data, _ = await asyncio.to_thread(get_object, image_url[len("/api/files/"):].split("?")[0])
        return data
    resp = await asyncio.to_thread(requests.get, image_url, timeout=30)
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


async def generate_stack_kit(name: str, components: list) -> dict:
    """Returns {image_url, description, errors}; raises ValueError if both fail."""
    products = await _resolve_products(components)
    img, desc = await asyncio.gather(_generate_image(name, products), _generate_description(name, products),
                                     return_exceptions=True)
    errors = {}
    for key, val in (("image", img), ("description", desc)):
        if isinstance(val, Exception):
            logger.error(f"Bundle AI {key} failed for '{name}': {val}")
            errors[key] = str(val)[:200]
    if len(errors) == 2:
        raise ValueError("Both image and description generation failed")
    return {"image_url": None if "image" in errors else img,
            "description": None if "description" in errors else desc, "errors": errors}
