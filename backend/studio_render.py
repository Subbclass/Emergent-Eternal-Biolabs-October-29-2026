"""White-studio product photo: ONE master scene (blank-label vial on a glossy white floor) + the product's exact label
artwork wrapped onto it — identical to the v4 renders every product already uses (scripts/build_product_images_v3.py).
Called when an admin saves a product without a photo, or presses "Generate studio render"."""
import asyncio
import math
import re
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from core import db
from storage import APP_NAME, put_object

ASSETS = Path(__file__).with_name("assets") / "studio"
RENDER_PREFIX = f"{APP_NAME}/products-v4"
TEXT_COLOR = (6, 6, 5)
LABEL_W, LABEL_H = 1774, 887
NAME_BAND = (895, 185, 1680, 300)
DOSE_BAND = (1026, 372, 1542, 480)
CLEAN_BAND_Y = (58, 183)
CENTER_X, NAME_CY, DOSE_CY = 1288, 240, 426
NAME_CAP, DOSE_CAP = 50, 56
BODY_X, LABEL_Y = (379, 645), (462, 694)
REFLECT_Y0, REFLECT_ALPHA = 768, 0.28
ARC_DEG = 75
LABEL_BRIGHTNESS, LABEL_CONTRAST = 0.84, 1.10


def slugify(name: str, dosage: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", f"{name} {dosage or ''}".lower()).strip("-")


def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(ASSETS / "Michroma.ttf"), size)


def _tracked_width(text: str, font, tracking: float) -> float:
    return sum(font.getlength(c) for c in text) + tracking * max(0, len(text) - 1)


def _draw_tracked(draw, text: str, font, tracking: float, cx: float, cy: float) -> None:
    box = font.getbbox("H")
    x = cx - _tracked_width(text, font, tracking) / 2
    y = cy - (box[3] - box[1]) / 2 - box[1]
    for c in text:
        draw.text((x, y), c, font=font, fill=TEXT_COLOR)
        x += font.getlength(c) + tracking


def _fit_text(text: str, target_cap: int, max_w: int, track_em: float):
    size = int(target_cap / 0.72)
    while size > 18:
        f = _font(size)
        if _tracked_width(text, f, track_em * size) <= max_w:
            return f, track_em * size, size
        size -= 2
    return _font(18), track_em * 18, 18


def _split_two_lines(text: str):
    words = text.split(" ")
    best, bestd = None, 1e9
    for i in range(1, len(words)):
        l1, l2 = " ".join(words[:i]), " ".join(words[i:])
        if l1.count("(") == l1.count(")") and abs(len(l1) - len(l2)) < bestd:
            best, bestd = (l1, l2), abs(len(l1) - len(l2))
    return best


@lru_cache(maxsize=1)
def _template() -> Image.Image:
    im = Image.open(ASSETS / "label_sample.png").convert("RGB")
    src = im.crop((0, CLEAN_BAND_Y[0], LABEL_W, CLEAN_BAND_Y[1]))
    for (x0, y0, x1, y1) in (NAME_BAND, DOSE_BAND):
        patch = src.crop((x0, 0, x1, src.height)).resize((x1 - x0, y1 - y0), Image.LANCZOS)
        mask = Image.new("L", patch.size, 255)
        ImageDraw.Draw(mask).rectangle([0, 0, patch.width - 1, patch.height - 1], outline=0, width=6)
        im.paste(patch, (x0, y0), mask.filter(ImageFilter.GaussianBlur(4)))
    return im


@lru_cache(maxsize=1)
def _master() -> Image.Image:
    return Image.open(ASSETS / "master_white_5ml.jpg").convert("RGB")


def render_label(name: str, dosage: str) -> Image.Image:
    im = _template().copy()
    d = ImageDraw.Draw(im)
    name_txt = name.upper()
    max_name_w = NAME_BAND[2] - NAME_BAND[0] - 10
    f, tr, size = _fit_text(name_txt, NAME_CAP, max_name_w, 0.10)
    lines = _split_two_lines(name_txt) if size < 42 and " " in name_txt else None
    if lines:
        s = min(_fit_text(lines[0], 40, max_name_w, 0.10)[2], _fit_text(lines[1], 40, max_name_w, 0.10)[2])
        _draw_tracked(d, lines[0], _font(s), 0.10 * s, CENTER_X, NAME_CY - 32)
        _draw_tracked(d, lines[1], _font(s), 0.10 * s, CENTER_X, NAME_CY + 32)
    else:
        _draw_tracked(d, name_txt, f, tr, CENTER_X, NAME_CY)
    dose_txt = re.sub(r"\s*", "", dosage or "").upper().replace("+", " + ")
    if dose_txt:
        f, tr, _ = _fit_text(dose_txt, DOSE_CAP, DOSE_BAND[2] - DOSE_BAND[0] - 16, 0.38)
        _draw_tracked(d, dose_txt, f, tr, CENTER_X - 4, DOSE_CY)
    return im


def _label_pixels(label: Image.Image, lab_h: int) -> np.ndarray:
    lab = np.asarray(label.resize((LABEL_W, lab_h), Image.LANCZOS), dtype=np.float32)
    return np.clip((lab - 128.0) * LABEL_CONTRAST + 128.0, 0, 255) * LABEL_BRIGHTNESS


def _cylinder_map(body_w: int):
    """Per-column angle on the vial, where the label is visible, and the label x it samples from."""
    R = body_w / 2.0
    xs = np.arange(body_w, dtype=np.float32)
    theta = np.arcsin(np.clip((xs - R + 0.5) / R, -0.9999, 0.9999))
    theta_max = math.radians(ARC_DEG)
    u = (theta + theta_max) / (2 * theta_max)
    return theta, (u >= 0) & (u <= 1), np.clip(u, 0, 1) * (LABEL_W - 1)


def _warp(lab: np.ndarray, ux: np.ndarray) -> np.ndarray:
    x0 = np.floor(ux).astype(int)
    x1 = np.minimum(x0 + 1, LABEL_W - 1)
    frac = (ux - x0)[None, :, None]
    return lab[:, x0] * (1 - frac) + lab[:, x1] * frac


def _shade_like_glass(warped: np.ndarray, region: Image.Image, theta: np.ndarray) -> np.ndarray:
    glass = np.asarray(region.convert("L").filter(ImageFilter.GaussianBlur(5)), dtype=np.float32)
    shade = np.clip(glass / max(np.median(glass), 1.0), 0.72, 1.10)
    warped = np.clip(warped * shade[:, :, None], 0, 255)
    edge = (np.clip(np.cos(theta) * 1.6, 0, 1.0) ** 0.5)[None, :, None]
    return warped * edge + np.asarray(region, dtype=np.float32) * (1 - edge)


def _paste_with_reflection(out: Image.Image, patch: Image.Image, valid: np.ndarray, box: tuple) -> None:
    lab_h = box[3] - box[1]
    out.paste(patch, box, Image.fromarray(np.repeat((valid * 255).astype(np.uint8)[None, :], lab_h, axis=0)))
    fade = np.linspace(REFLECT_ALPHA, 0.0, lab_h, dtype=np.float32)[:, None]
    refl = patch.transpose(Image.FLIP_TOP_BOTTOM).filter(ImageFilter.GaussianBlur(2.5))
    out.paste(refl, (box[0], REFLECT_Y0), Image.fromarray((valid[None, :] * fade * 255).astype(np.uint8)))


def wrap_label(label: Image.Image) -> Image.Image:
    master = _master()
    box = (BODY_X[0], LABEL_Y[0], BODY_X[1], LABEL_Y[1])
    theta, valid, ux = _cylinder_map(box[2] - box[0])
    region = master.crop(box)
    warped = _shade_like_glass(_warp(_label_pixels(label, box[3] - box[1]), ux), region, theta)
    out = master.copy()
    _paste_with_reflection(out, Image.fromarray(warped.astype(np.uint8)), valid, box)
    return out


def render_product_jpeg(name: str, dosage: str) -> bytes:
    buf = BytesIO()
    wrap_label(render_label(name, dosage)).save(buf, "JPEG", quality=92, optimize=True)
    return buf.getvalue()


async def studio_render_url(name: str, dosage: str) -> str:
    """Render + upload the white-studio photo for this name/dosage; returns its /api/files URL."""
    data = await asyncio.to_thread(render_product_jpeg, name.strip(), (dosage or "").strip())
    path = f"{RENDER_PREFIX}/{slugify(name, dosage)}.jpg"
    result = await asyncio.to_thread(put_object, path, data, "image/jpeg")
    now = datetime.now(timezone.utc).isoformat()
    await db.files.update_one(
        {"storage_path": path},
        {"$set": {"content_type": "image/jpeg", "size": result.get("size", len(data)), "is_deleted": False, "updated_at": now},
         "$setOnInsert": {"id": str(uuid.uuid4()), "original_filename": path.rsplit("/", 1)[-1], "created_at": now}},
        upsert=True)
    return f"/api/files/{path}"
