"""Render style samples for the product-photo refresh (reference-based so the label stays exact).
Usage: python scripts/image_style_samples.py <style_key|all> [slug ...]
Outputs /app/memory/samples/<style>_<slug>.png (or scripts/output/vials_v2/<slug>.png with --final)."""
import asyncio
import base64
import os
import sys
import uuid
from pathlib import Path

from dotenv import load_dotenv
from emergentintegrations.llm.chat import ImageContent, LlmChat, UserMessage

load_dotenv("/app/backend/.env")

VIALS = Path("/app/scripts/output/vials")
SAMPLES = Path("/app/memory/samples")
FINAL = Path("/app/scripts/output/vials_v2")

COMMON = (
    "Re-photograph this exact peptide vial as a premium 1:1 e-commerce product image. Keep the vial, cap and especially the "
    "label EXACTLY as in the reference: same text, logo, colours and layout — do not invent, blur or restyle any label text. "
    "Fix the washed-out look: deep blacks, clean highlights, strong micro-contrast on the glass and crisp label edges, "
    "colour-managed for HDR displays (no clipped whites, no haze). Vial centred, upright, filling about 60% of the frame height. "
    "No extra objects, hands, text or watermarks. "
)
SHARP = ("Render it tack-sharp like a high-end macro product shot: crisp high-acuity edges on the glass and cap, strong local "
         "contrast with deep shadow detail in the glass and under the cap, crisp legible label text, zero haze. The scene is bright "
         "and white-themed but NEVER clipped or washed out — whites stay textured, the vial reads with real depth against it. ")
STYLES = {
    "taupe": COMMON + "Backdrop: seamless warm taupe-greige studio sweep (mid-tone, about 45% grey), soft directional "
                      "daylight from the upper left, a grounded soft shadow under the vial and a gentle darker vignette at the edges.",
    "charcoal": COMMON + "Backdrop: deep charcoal-graphite studio, a soft spotlight pool behind the vial, subtle warm rim light on "
                         "the glass edges, the label brightly and evenly lit; moody, high-end pharmaceutical look.",
    "stone": COMMON + "Backdrop: the vial stands on a light grey honed stone slab with a faint reflection, against a smooth neutral "
                      "grey gradient (lighter at top, darker at bottom); cool, clinical editorial catalogue lighting.",
    # Round 2 — white theme + granite slab + the sharpness of the charcoal render
    "white_granite": COMMON + SHARP + "Backdrop: clean bright white seamless studio wall with a very soft neutral falloff; the vial "
                     "stands on a light grey polished granite slab with fine speckle and a faint crisp reflection; soft directional "
                     "daylight from the upper left with a defined contact shadow.",
    "warm_granite": COMMON + SHARP + "Backdrop: warm off-white (soft cream paper tone) seamless wall; the vial stands on a pale "
                    "warm-grey honed granite slab with subtle speckle and a soft reflection; gentle warm daylight, a defined soft "
                    "shadow under the vial, slightly darker slab edge in the foreground for grounding.",
    # Round 3 — master scene for the deterministic pipeline: blank label, white marble
    "marble_master": COMMON.replace("Keep the vial, cap and especially the label EXACTLY as in the reference: same text, logo, colours and layout — do not invent, blur or restyle any label text. ",
                                    "Keep the vial shape, silver flip-off cap and proportions exactly as in the reference, but make the label a COMPLETELY BLANK matte cream paper label: no text, no logo, no lines, no marks of any kind, just the plain cream label wrapped around the glass. ")
                     + SHARP + "Backdrop: clean bright white seamless studio wall with a very soft neutral falloff; the vial stands on a "
                       "polished white marble slab with delicate soft-grey veining (low contrast, elegant, not busy) and a faint crisp "
                       "reflection; soft directional daylight from the upper left with a defined but soft contact shadow.",
    "white_master": COMMON.replace("Keep the vial, cap and especially the label EXACTLY as in the reference: same text, logo, colours and layout — do not invent, blur or restyle any label text. ",
                                   "Keep the vial shape, silver flip-off cap and proportions exactly as in the reference, but make the label a COMPLETELY BLANK matte cream paper label: no text, no logo, no lines, no marks of any kind, just the plain cream label wrapped around the glass. ")
                    + SHARP + "Backdrop: pure white seamless studio — the vial stands on a glossy white reflective surface (like polished "
                      "white acrylic) that shows a soft, clean mirror reflection of the vial fading out below it; the white wall behind "
                      "blends into the floor with no visible horizon line; soft directional daylight from the upper left, a soft contact "
                      "shadow. No marble, no stone, no texture — just clean white with the reflection.",
    "white_darkslab": COMMON + SHARP + "Backdrop: bright white studio wall; the vial stands on a darker charcoal-grey granite slab "
                      "(polished, fine speckle) that grounds the composition with contrast and a crisp mirror-like reflection; cool "
                      "clean daylight with a touch of rim light on the glass edges.",
}


async def render(style: str, slug: str, out_dir: Path) -> Path:
    ref = (VIALS / f"{slug}.png").read_bytes()
    chat = LlmChat(api_key=os.environ["EMERGENT_LLM_KEY"], session_id=f"style-{uuid.uuid4().hex}",
                   system_message="You are a world-class product photographer and retoucher.")
    chat.with_model("gemini", "gemini-3.1-flash-image-preview").with_params(modalities=["image", "text"])
    msg = UserMessage(text=STYLES[style], file_contents=[ImageContent(base64.b64encode(ref).decode())])
    _, images = await chat.send_message_multimodal_response(msg)
    if not images:
        raise RuntimeError(f"no image for {style}/{slug}")
    mime = images[0].get("mime_type") or "image/png"
    ext = "jpg" if "jpeg" in mime else "png"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / (f"{slug}.{ext}" if out_dir == FINAL else f"{style}_{slug}.{ext}")
    out.write_bytes(base64.b64decode(images[0]["data"]))
    return out


async def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    final = "--final" in sys.argv
    style_arg, slugs = args[0], args[1:] or ["bpc-157-10mg"]
    styles = list(STYLES) if style_arg == "all" else style_arg.split(",")
    for slug in slugs:
        for style in styles:  # sequential — the universal key rejects concurrent requests
            for attempt in range(3):
                try:
                    print("ok", await render(style, slug, FINAL if final else SAMPLES), flush=True)
                    break
                except Exception as e:  # noqa: BLE001
                    print(f"retry {attempt + 1} {style}/{slug}: {str(e)[:120]}", flush=True)
                    await asyncio.sleep(5 * (attempt + 1))


if __name__ == "__main__":
    asyncio.run(main())
