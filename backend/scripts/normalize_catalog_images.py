"""Turn the raw catalog photos into one consistent catalog look: background removed, the piece centred on a single plain
backdrop at one size, one padding, with a soft contact shadow.

    raw:    data/fixtures/catalog/raw/<SKU>.jpg     (untouched downloads, committed so this can be redone)
    output: data/fixtures/catalog/<SKU>.jpg         (what the app uses)

Needs rembg, which is a development-time tool only (it is NOT an app dependency and is not needed to run or test the app):

    python -m venv .rembg-venv && .rembg-venv/Scripts/pip install "rembg[cpu]" pillow
    .rembg-venv/Scripts/python scripts/normalize_catalog_images.py [SKU ...]

The first run downloads the rembg model (isnet-general-use, about 170 MB) into ~/.u2net.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.seed_catalog import CATALOG, CATALOG_DIR  # noqa: E402

SIZE = 800                    # output is SIZE x SIZE
BACKDROP = (244, 244, 242)    # one warm light grey for every piece
FILL = 0.76                   # the piece fills at most this fraction of the canvas (even padding all round)
SHADOW_OPACITY, SHADOW_BLUR, SHADOW_DROP = 0.20, 14, 0.02
MODEL = "isnet-general-use"
# Photos where the piece sits among props (a box, a bowl, flowers, a book): crop to the piece first so the background remover
# does not pick the prop. Fractions of the raw photo: (left, top, right, bottom).
CROPS = {
    "SKU-1003": (0.33, 0.40, 0.70, 0.66), "SKU-1012": (0.35, 0.30, 0.70, 0.55),
    "SKU-1017": (0.30, 0.38, 0.70, 0.60), "SKU-1021": (0.20, 0.60, 0.80, 0.90), "SKU-2004": (0.30, 0.00, 0.90, 0.62),
    "SKU-3001": (0.10, 0.48, 0.85, 0.66), "SKU-5001": (0.35, 0.35, 0.85, 0.95), "SKU-5004": (0.00, 0.25, 0.55, 0.90),
    "SKU-1022": (0.28, 0.28, 0.72, 0.72),
}
MIN_PART = 0.08  # drop cut-out fragments (text, streaks, props) smaller than this share of the largest piece


def drop_fragments(cut):
    """Keep only the main parts of the cut-out: small separate bits are almost always a prop, printed text or a light streak."""
    import numpy as np
    from PIL import Image
    from scipy import ndimage

    a = np.array(cut.getchannel("A")) > 24
    # join parts separated by a small gap (a chain link, the two earrings of a pair) before judging their size
    grown = ndimage.binary_dilation(a, iterations=max(3, max(a.shape) // 60))
    labels, n = ndimage.label(grown)
    if n <= 1:
        return cut
    sizes = ndimage.sum(a, labels, range(1, n + 1))
    keep = np.isin(labels, [i + 1 for i, s in enumerate(sizes) if s >= MIN_PART * sizes.max()]) & a
    arr = np.array(cut)
    arr[..., 3] = np.where(keep, arr[..., 3], 0)
    return Image.fromarray(arr, "RGBA")


def normalize(raw: Path, out: Path, session) -> None:
    from PIL import Image, ImageFilter
    from rembg import remove

    src = Image.open(raw).convert("RGB")
    if raw.stem in CROPS:
        l, tp, r, b = CROPS[raw.stem]
        src = src.crop((round(l * src.width), round(tp * src.height), round(r * src.width), round(b * src.height)))
    cut = remove(src, session=session)                      # RGBA, background transparent
    cut = drop_fragments(cut)
    alpha = cut.getchannel("A").point(lambda v: 255 if v > 24 else 0)
    box = alpha.getbbox()
    if box is None:
        raise RuntimeError(f"{raw.name}: nothing left after background removal")
    cut = cut.crop(box)
    s = SIZE * FILL / max(cut.size)
    cut = cut.resize((max(1, round(cut.width * s)), max(1, round(cut.height * s))), Image.LANCZOS)
    canvas = Image.new("RGB", (SIZE, SIZE), BACKDROP)
    x, y = (SIZE - cut.width) // 2, (SIZE - cut.height) // 2
    shadow = Image.new("L", (SIZE, SIZE), 0)
    shadow.paste(cut.getchannel("A"), (x, y + round(SIZE * SHADOW_DROP)))
    shadow = shadow.filter(ImageFilter.GaussianBlur(SHADOW_BLUR)).point(lambda v: round(v * SHADOW_OPACITY))
    canvas.paste((60, 60, 60), (0, 0), shadow)
    canvas.paste(cut, (x, y), cut.getchannel("A"))
    canvas.save(out, "JPEG", quality=90, optimize=True)


def main(skus: list[str]) -> int:
    from rembg import new_session
    folder = ROOT / CATALOG_DIR
    session = new_session(MODEL)
    for sku, *_ in CATALOG:
        if skus and sku not in skus:
            continue
        normalize(folder / "raw" / f"{sku}.jpg", folder / f"{sku}.jpg", session)
        print("done", sku, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
