"""Turn logo/logo.png (the artwork as exported) into the logo and favicon files the app uses.

    python logo/make_assets.py        # run from the repo root with the backend venv (needs pillow, numpy, opencv)

The export has a faint halo of semi-transparent yellow and red pixels around the shape. This keeps only the solid artwork, drops
specks, gives the edge a clean 1-2 px anti-aliased falloff using the artwork's own gold (no coloured fringe), crops to the shape and
writes (into frontend/public):

    logo.png              512 px, transparent: the main logo (header crest, chat avatar, first page)
    favicon.ico           16, 32 and 48 px transparent, no background
    favicon-32.png, apple-touch-icon.png (180), icon-192.png, icon-512.png   transparent
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "logo" / "logo.png"
OUT = ROOT / "frontend" / "public"
SOLID_ALPHA = 190      # a pixel this opaque is part of the artwork
MIN_PIECE_PX = 400     # smaller solid pieces are specks
TILE_TOP, TILE_BOTTOM = (61, 12, 24), (14, 5, 8)  # maroon to near black, the app's palette


def clean(src: Image.Image) -> Image.Image:
    a = np.array(src.convert("RGBA"))
    solid = (a[..., 3] >= SOLID_ALPHA).astype(np.uint8)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(solid, 8)
    keep = np.zeros_like(solid)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= MIN_PIECE_PX:
            keep[lab == i] = 1
    # every pixel takes the colour of its nearest solid pixel: nothing of the old fringe colour survives
    _, labels = cv2.distanceTransformWithLabels((1 - keep).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    ys, xs = np.where(keep == 1)
    where_y = np.zeros(int(labels.max()) + 1, np.int32)
    where_x = np.zeros_like(where_y)
    where_y[labels[ys, xs]], where_x[labels[ys, xs]] = ys, xs
    rgb = a[..., :3][where_y[labels], where_x[labels]]
    soft = cv2.GaussianBlur(keep.astype(np.float32), (0, 0), 1.1)
    alpha = np.clip((soft - 0.25) / 0.5, 0, 1)
    out = np.dstack([rgb, (alpha * 255).astype(np.uint8)])
    return Image.fromarray(out, "RGBA")


def crop_square(im: Image.Image, pad: float = 0.04) -> Image.Image:
    box = im.getchannel("A").point(lambda v: 255 if v > 20 else 0).getbbox()
    im = im.crop(box)
    side = int(max(im.size) * (1 + 2 * pad))
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(im, ((side - im.width) // 2, (side - im.height) // 2), im)
    return canvas


def tile(logo: Image.Image, size: int, fill: float) -> Image.Image:
    """The logo alone on a transparent square (no background tile)."""
    s = size * 4
    if True:
        base = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        mark = logo.resize((int(s * fill), int(s * fill)), Image.LANCZOS)
        base.alpha_composite(mark, ((s - mark.width) // 2, (s - mark.height) // 2))
        return base.resize((size, size), Image.LANCZOS)  # draw large, then shrink: smooth corners
    base = Image.new("RGBA", (s, s))
    px = base.load()
    for y in range(s):
        t = y / (s - 1)
        row = tuple(int(TILE_TOP[i] * (1 - t) + TILE_BOTTOM[i] * t) for i in range(3)) + (255,)
        for x in range(s):
            px[x, y] = row
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.22), fill=255)
    base.putalpha(mask)
    mark = logo.resize((int(s * fill), int(s * fill)), Image.LANCZOS)
    base.alpha_composite(mark, ((s - mark.width) // 2, (s - mark.height) // 2 + int(s * 0.01)))
    return base.resize((size, size), Image.LANCZOS)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    logo = crop_square(clean(Image.open(SRC)))
    logo.resize((512, 512), Image.LANCZOS).save(OUT / "logo.png", optimize=True)
    for size, name, fill in ((32, "favicon-32.png", 0.96), (180, "apple-touch-icon.png", 0.92), (192, "icon-192.png", 0.92), (512, "icon-512.png", 0.92)):
        tile(logo, size, fill).save(OUT / name, optimize=True)
    ico = [tile(logo, s, 0.96) for s in (16, 32, 48)]
    ico[2].save(OUT / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)], append_images=ico[:2])
    print("wrote", ", ".join(sorted(p.name for p in OUT.iterdir())))


if __name__ == "__main__":
    main()
