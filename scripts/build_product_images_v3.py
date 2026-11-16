"""Deterministic product photos: ONE master scene (white reflective studio, blank label) + each product's exact label artwork
wrapped onto it, so every image is identical except for the label. Uploads to products-v4/<slug>.jpg and writes
backend/product_images_v2.json {"version": 3, "entries": [...]} for product_images.migrate_product_images_v2().
Run: python scripts/build_product_images_v3.py [--source=https://eternalbiolabs.ca] [--no-upload]"""
import json
import math
import os
import re
import sys
from pathlib import Path

import numpy as np
import requests
from dotenv import load_dotenv
from PIL import Image, ImageFilter

sys.path.insert(0, "/app/scripts")
from generate_labels import LABEL_W, build_template, render_label  # noqa: E402

load_dotenv("/app/backend/.env")

MASTER = Path("/app/scripts/assets/master_white_5ml.jpg")
OUT = Path("/app/scripts/output/vials_v4")
LABELS_OUT = Path("/app/scripts/output/labels")
MANIFEST = Path("/app/backend/product_images_v2.json")
STORAGE_URL = "https://integrations.emergentagent.com/objstore/api/v1/storage"
VERSION = 4
# Blank-label box on the master (measured): the cream label spans the full visible body width.
BODY_X = (379, 645)
LABEL_Y = (462, 694)
REFLECT_Y0 = 768       # where the label's mirror image starts on the glossy floor
REFLECT_ALPHA = 0.28   # strength of the reflected label at its top, fading to 0
ARC_DEG = 75  # artwork spans ±75° of the front arc, same stylisation as the v1 renders
LABEL_BRIGHTNESS = 0.84  # the master's label lighting reads washed-out; darken the artwork only
LABEL_CONTRAST = 1.10   # and give the cream paper + ink a touch more punch
SOURCE = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--source=")), "https://eternalbiolabs.ca")


def slugify(p: dict) -> str:
    return re.sub(r"[^a-z0-9]+", "-", f"{p['name']} {p.get('dosage', '')}".lower()).strip("-")


def wrap_label(master: Image.Image, label: Image.Image, brightness: float = LABEL_BRIGHTNESS, contrast: float = LABEL_CONTRAST) -> Image.Image:
    bx0, bx1 = BODY_X
    y0, y1 = LABEL_Y
    body_w, lab_h = bx1 - bx0, y1 - y0
    R = body_w / 2.0
    lab = np.asarray(label.resize((LABEL_W, lab_h), Image.LANCZOS), dtype=np.float32)
    lab = np.clip((lab - 128.0) * contrast + 128.0, 0, 255) * brightness
    xs = np.arange(body_w, dtype=np.float32)
    theta = np.arcsin(np.clip((xs - R + 0.5) / R, -0.9999, 0.9999))
    theta_max = math.radians(ARC_DEG)
    u = (theta + theta_max) / (2 * theta_max)
    valid = (u >= 0) & (u <= 1)
    ux = np.clip(u, 0, 1) * (LABEL_W - 1)
    x0 = np.floor(ux).astype(int)
    x1 = np.minimum(x0 + 1, LABEL_W - 1)
    frac = (ux - x0)[None, :, None]
    warped = lab[:, x0] * (1 - frac) + lab[:, x1] * frac
    box = (bx0, y0, bx1, y1)
    region = master.crop(box)
    glass = np.asarray(region.convert("L").filter(ImageFilter.GaussianBlur(5)), dtype=np.float32)
    shade = np.clip(glass / max(np.median(glass), 1.0), 0.72, 1.10)
    warped = np.clip(warped * shade[:, :, None], 0, 255)
    edge = np.clip(np.cos(theta) * 1.6, 0, 1.0) ** 0.5
    warped = warped * edge[None, :, None] + np.asarray(region, dtype=np.float32) * (1 - edge[None, :, None])
    out = master.copy()
    patch = Image.fromarray(warped.astype(np.uint8))
    mask = Image.fromarray(np.repeat((valid * 255).astype(np.uint8)[None, :], lab_h, axis=0))
    out.paste(patch, box, mask)
    # mirror the label into the glossy-floor reflection, fading out downwards
    fade = np.linspace(REFLECT_ALPHA, 0.0, lab_h, dtype=np.float32)[:, None]
    refl_alpha = (valid[None, :] * fade * 255).astype(np.uint8)
    refl = patch.transpose(Image.FLIP_TOP_BOTTOM).filter(ImageFilter.GaussianBlur(2.5))
    out.paste(refl, (bx0, REFLECT_Y0), Image.fromarray(refl_alpha))
    return out


def storage_key() -> str:
    key = os.environ.get("STORAGE_EMERGENT_KEY") or os.environ["EMERGENT_LLM_KEY"]
    return requests.post(f"{STORAGE_URL}/init", json={"emergent_key": key}, timeout=30).json()["storage_key"]


def main() -> None:
    upload = "--no-upload" not in sys.argv
    OUT.mkdir(parents=True, exist_ok=True)
    LABELS_OUT.mkdir(parents=True, exist_ok=True)
    master = Image.open(MASTER).convert("RGB")
    template = build_template()
    products = requests.get(f"{SOURCE}/api/products", timeout=30).json()
    key = storage_key() if upload else None
    entries = []
    for p in sorted(products, key=slugify):
        slug = slugify(p)
        label = render_label(template, p["name"], p.get("dosage", ""))
        label.save(LABELS_OUT / f"{slug}.png")
        img = wrap_label(master, label)
        out = OUT / f"{slug}.jpg"
        img.save(out, "JPEG", quality=92, optimize=True)
        data = out.read_bytes()
        path = f"eternal-biolabs/products-v4/{slug}.jpg"
        if upload:
            r = requests.put(f"{STORAGE_URL}/objects/{path}", headers={"X-Storage-Key": key, "Content-Type": "image/jpeg"}, data=data, timeout=120)
            r.raise_for_status()
        entries.append({"name": p["name"], "dosage": p.get("dosage", ""), "slug": slug, "path": path,
                        "size": len(data), "content_type": "image/jpeg", "previous_image_url": p["image_url"]})
        print(f"ok {slug} ({len(data) // 1024}KB)", flush=True)
    MANIFEST.write_text(json.dumps({"version": VERSION, "entries": entries}, indent=1))
    print("done", len(entries), flush=True)


if __name__ == "__main__":
    main()
