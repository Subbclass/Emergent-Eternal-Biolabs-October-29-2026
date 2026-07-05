"""Generate 40x20mm product labels from the sample template and composite onto vial photos."""
import os, re, sys, math
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageChops
from pymongo import MongoClient
from dotenv import load_dotenv

load_dotenv('/app/backend/.env')

ASSETS = '/app/scripts/assets'
FONTS = '/app/scripts/fonts'
OUT = '/app/scripts/output'
os.makedirs(f'{OUT}/labels', exist_ok=True)
os.makedirs(f'{OUT}/labels_pdf', exist_ok=True)
os.makedirs(f'{OUT}/vials', exist_ok=True)

LABEL_W, LABEL_H = 1774, 887          # 40mm x 20mm  -> 44.35 px/mm
PX_PER_MM = LABEL_W / 40.0
PDF_DPI = PX_PER_MM * 25.4            # 1126.49
TEXT_COLOR = (6, 6, 5)

NAME_BAND = (895, 185, 1680, 300)     # erase region for product name
DOSE_BAND = (1026, 372, 1542, 480)    # erase region inside dosage box
CLEAN_BAND_Y = (58, 183)              # clean background rows used as fill source
CENTER_X = 1288
NAME_CY = 240
DOSE_CY = 426
NAME_CAP = 50
DOSE_CAP = 56

michroma = lambda s: ImageFont.truetype(f'{FONTS}/Michroma.ttf', s)


def cap_height(font):
    b = font.getbbox('H')
    return b[3] - b[1], b[1]


def tracked_width(text, font, tracking):
    w = sum(font.getlength(c) for c in text)
    return w + tracking * max(0, len(text) - 1)


def draw_tracked(draw, text, font, tracking, cx, cy, fill=TEXT_COLOR):
    ch, top = cap_height(font)
    w = tracked_width(text, font, tracking)
    x = cx - w / 2
    y = cy - ch / 2 - top
    for c in text:
        draw.text((x, y), c, font=font, fill=fill)
        x += font.getlength(c) + tracking


def fit_text(text, target_cap, max_w, track_em):
    """Return (font, tracking, width) scaled down until text fits max_w."""
    size = int(target_cap / 0.72)
    while size > 18:
        f = michroma(size)
        tr = track_em * size
        w = tracked_width(text, f, tr)
        if w <= max_w:
            return f, tr, w, size
        size -= 2
    f = michroma(18)
    return f, track_em * 18, tracked_width(text, f, track_em * 18), 18


def split_two_lines(text):
    words = text.split(' ')
    if len(words) < 2:
        return None
    best, bestd = None, 1e9
    for i in range(1, len(words)):
        l1, l2 = ' '.join(words[:i]), ' '.join(words[i:])
        if l1.count('(') != l1.count(')'):
            continue
        d = abs(len(l1) - len(l2))
        if d < bestd:
            best, bestd = (l1, l2), d
    return best


def build_template():
    im = Image.open(f'{ASSETS}/label_sample.png').convert('RGB')
    src = im.crop((0, CLEAN_BAND_Y[0], LABEL_W, CLEAN_BAND_Y[1]))
    for (x0, y0, x1, y1) in (NAME_BAND, DOSE_BAND):
        patch = src.crop((x0, 0, x1, src.height)).resize((x1 - x0, y1 - y0), Image.LANCZOS)
        mask = Image.new('L', patch.size, 255)
        md = ImageDraw.Draw(mask)
        md.rectangle([0, 0, patch.width - 1, patch.height - 1], outline=0, width=6)
        mask = mask.filter(ImageFilter.GaussianBlur(4))
        im.paste(patch, (x0, y0), mask)
    return im


def render_label(template, name, dosage):
    im = template.copy()
    d = ImageDraw.Draw(im)
    name_txt = name.upper()
    max_name_w = NAME_BAND[2] - NAME_BAND[0] - 10
    f, tr, w, size = fit_text(name_txt, NAME_CAP, max_name_w, 0.10)
    if size < 42 and ' ' in name_txt:
        lines = split_two_lines(name_txt)
        if lines:
            f1, tr1, _, s1 = fit_text(lines[0], 40, max_name_w, 0.10)
            f2, tr2, _, s2 = fit_text(lines[1], 40, max_name_w, 0.10)
            s = min(s1, s2)
            f1 = f2 = michroma(s)
            tr1 = tr2 = 0.10 * s
            draw_tracked(d, lines[0], f1, tr1, CENTER_X, NAME_CY - 32)
            draw_tracked(d, lines[1], f2, tr2, CENTER_X, NAME_CY + 32)
        else:
            draw_tracked(d, name_txt, f, tr, CENTER_X, NAME_CY)
    else:
        draw_tracked(d, name_txt, f, tr, CENTER_X, NAME_CY)

    dose_txt = re.sub(r'\s*', '', dosage).upper().replace('+', ' + ')
    max_dose_w = DOSE_BAND[2] - DOSE_BAND[0] - 16
    f, tr, w, size = fit_text(dose_txt, DOSE_CAP, max_dose_w, 0.38)
    draw_tracked(d, dose_txt, f, tr, CENTER_X - 4, DOSE_CY)
    return im


# ---------------- vial compositing ----------------
VIALS = {
    '10ml': {'file': 'vial_10ml.png', 'scale': 2, 'body_x': (56, 359), 'body_y': (250, 745), 'crop_top': 3},
    '5ml':  {'file': 'vial_5ml.png',  'scale': 4, 'body_x': (33, 168), 'body_y': (92, 278)},
}
VIAL_DIAMETER_MM = 22.0


def choose_vial(dosage):
    d = dosage.lower()
    nums = [float(n) for n in re.findall(r'[\d.]+', d)]
    total = sum(nums) if nums else 0
    if 'ml' in d:
        return '10ml' if total >= 10 else '5ml'
    if 'iu' in d:
        return '10ml' if total >= 1000 else '5ml'
    return '10ml' if total >= 50 else '5ml'


def wrap_label_on_vial(label, vial_key):
    cfg = VIALS[vial_key]
    sc = cfg['scale']
    vial = Image.open(f"{ASSETS}/{cfg['file']}").convert('RGB')
    ct = cfg.get('crop_top', 0)
    vial = vial.crop((0, ct, vial.width, vial.height))
    vial = vial.resize((vial.width * sc, vial.height * sc), Image.LANCZOS)
    bx0, bx1 = cfg['body_x'][0] * sc, cfg['body_x'][1] * sc
    by0, by1 = (cfg['body_y'][0] - ct) * sc, (cfg['body_y'][1] - ct) * sc
    body_w = bx1 - bx0
    px_per_mm = body_w / VIAL_DIAMETER_MM
    r_mm = VIAL_DIAMETER_MM / 2
    R = body_w / 2.0
    lab_h = int(round(20.0 * px_per_mm))
    cy = (by0 + by1) // 2
    y_top = cy - lab_h // 2

    lab = np.asarray(label.resize((LABEL_W, lab_h), Image.LANCZOS), dtype=np.float32)
    W = LABEL_W

    xs = np.arange(body_w, dtype=np.float32)
    xn = np.clip((xs - R + 0.5) / R, -0.9999, 0.9999)
    theta = np.arcsin(xn)
    theta_max = math.radians(75)             # full label spans +/-75 deg of the front arc
    u = (theta + theta_max) / (2 * theta_max)
    valid = (u >= 0) & (u <= 1)
    ux = np.clip(u, 0, 1) * (W - 1)
    x0 = np.floor(ux).astype(int)
    x1 = np.minimum(x0 + 1, W - 1)
    frac = (ux - x0)[None, :, None]
    warped = lab[:, x0] * (1 - frac) + lab[:, x1] * frac   # (lab_h, body_w, 3)

    region_box = (bx0, y_top, bx1, y_top + lab_h)
    glass = np.asarray(vial.crop(region_box).convert('L').filter(ImageFilter.GaussianBlur(6)), dtype=np.float32)
    shade = np.clip(glass / max(np.median(glass), 1.0), 0.70, 1.12)
    warped = np.clip(warped * shade[:, :, None], 0, 255)

    # edge falloff so label edges darken with curvature
    edge = np.clip(np.cos(theta) * 1.6, 0, 1.0) ** 0.5
    warped = warped * edge[None, :, None] + np.asarray(vial.crop(region_box), dtype=np.float32) * (1 - edge[None, :, None])

    out = vial.copy()
    patch = Image.fromarray(warped.astype(np.uint8))
    if not valid.all():
        m = np.repeat((valid * 255).astype(np.uint8)[None, :], lab_h, axis=0)
        out.paste(patch, region_box, Image.fromarray(m))
    else:
        out.paste(patch, region_box)
    return out


def compose_store_image(vial_img, vial_key):
    size = 1000
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    dist = np.sqrt((xx - size * 0.5) ** 2 + (yy - size * 0.42) ** 2) / (size * 0.75)
    dist = np.clip(dist, 0, 1)
    c0 = np.array([252, 250, 246], dtype=np.float32)
    c1 = np.array([240, 233, 221], dtype=np.float32)
    bg = (c0[None, None] * (1 - dist[:, :, None]) + c1[None, None] * dist[:, :, None]).astype(np.uint8)
    canvas = Image.fromarray(bg)

    target_h = 780 if vial_key == '10ml' else 620
    ratio = target_h / vial_img.height
    v = vial_img.resize((int(vial_img.width * ratio), target_h), Image.LANCZOS)
    x = (size - v.width) // 2
    y = size - target_h - 90

    sh = Image.new('L', (size, size), 0)
    sd = ImageDraw.Draw(sh)
    sd.ellipse([x + v.width * 0.08, y + target_h - 26, x + v.width * 0.92, y + target_h + 18], fill=70)
    sh = sh.filter(ImageFilter.GaussianBlur(14))
    canvas = Image.composite(Image.new('RGB', (size, size), (170, 160, 145)), canvas, sh)

    region = canvas.crop((x, y, x + v.width, y + target_h))
    blended = ImageChops.multiply(region, v)
    canvas.paste(blended, (x, y))
    return canvas


def slugify(name, dosage):
    s = f'{name}-{dosage}'.lower()
    return re.sub(r'-+', '-', re.sub(r'[^a-z0-9]+', '-', s)).strip('-')


def main():
    only = sys.argv[1] if len(sys.argv) > 1 else None
    client = MongoClient(os.environ['MONGO_URL'])
    db = client[os.environ['DB_NAME']]
    products = list(db.products.find({}, {'id': 1, 'name': 1, 'dosage': 1}))
    template = build_template()
    pdf_pages = []
    manifest = []
    for p in products:
        slug = slugify(p['name'], p['dosage'])
        if only and only not in slug:
            continue
        label = render_label(template, p['name'], p['dosage'])
        label.save(f'{OUT}/labels/{slug}.png')
        label.save(f'{OUT}/labels_pdf/{slug}.pdf', 'PDF', resolution=PDF_DPI)
        pdf_pages.append(label)
        vial_key = choose_vial(p['dosage'])
        composite = compose_store_image(wrap_label_on_vial(label, vial_key), vial_key)
        composite.save(f'{OUT}/vials/{slug}.png')
        manifest.append((p['id'], slug, vial_key))
        print(f'{slug}  [{vial_key}]')
    if not only and pdf_pages:
        pdf_pages[0].save(f'{OUT}/labels_pdf/ALL_LABELS.pdf', 'PDF', resolution=PDF_DPI,
                          save_all=True, append_images=pdf_pages[1:])
    with open(f'{OUT}/manifest.txt', 'w') as f:
        for pid, slug, vk in manifest:
            f.write(f'{pid}\t{slug}\t{vk}\n')
    print(f'\nDone: {len(manifest)} products')


if __name__ == '__main__':
    main()
