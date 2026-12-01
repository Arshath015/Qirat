"""Offline photo reading with classical OpenCV (no model, no API key, no cost).

What it can honestly read from one product photo:
  * the metal tone(s): rose / yellow / white gold, and "two_tone" when white-gold parts sit with a warm metal,
  * how many small stones are visible (Hough circles + contours, ported from SpecVision AI's cv_pipeline).
What it cannot read, and does not pretend to: karat, weight, size, stone type or quality, or what is hidden.
Colour depends on lighting and white balance, so it is reported at photo confidence (0.6), below the level the
jeweller screen treats as settled, and it never overrides what the customer wrote (a disagreement is flagged instead).

How the metal tone is read (tuned on real product photos, not only synthetic ones):
  1. the piece is separated from the background (distance from the border colour); when that mask leaks to the image
     edges, GrabCut refines it. Narrow gaps are closed so a white-gold inset sitting between rose-gold bands stays inside
     the piece, and only the largest component is kept;
  2. detected stones (halo, pave, channel...) are masked out: diamonds are white but they are not white metal;
  3. each remaining pixel is classed warm-rose, warm-yellow or white-metal by hue and saturation (real rose gold sits at
     OpenCV hue ~5-17, yellow gold ~18-35; white metal is low saturation and bright), speckle is removed, and the shares
     decide: one tone >= 70% is that tone, two tones that each hold >= 30% (warm + white) is two-tone, else "unclear".
When a vision LLM is configured it adds to this (piece type, style); see app.spec.extract.
"""
from __future__ import annotations

from .schema import CONF_PHOTO, PhotoReading

MIN_SIDE_PX = 120
WORK_PX = 480
MIN_RADIUS_RATIO, MAX_RADIUS_RATIO = 0.016, 0.07  # stone radius as a fraction of the short side (SpecVision)
DUPLICATE_RATIO = 0.5
MAX_PLAUSIBLE_STONES = 24  # above this it is almost always reflections or engraving
SINGLE_TONE_SHARE = 0.70
SECOND_TONE_SHARE = 0.30
ROSE_MAX_HUE, ROSE_MIN_HUE_PINK = 17, 168  # OpenCV hue 0-179; rose gold is orange-pink
YELLOW_HUES = (18, 35)
WHITE_MAX_SAT = 28


def _unavailable(why: str) -> PhotoReading:
    return PhotoReading(available=False, warnings=[why])


def analyze_photo(image_bytes: bytes | None) -> PhotoReading:
    """Never raises: any problem becomes an honest 'not available' reading."""
    if not image_bytes:
        return _unavailable("No photo.")
    try:
        import cv2
        import numpy as np
    except ImportError:
        return _unavailable("Photo analysis needs opencv-python-headless and numpy, which are not installed.")
    try:
        return _analyze(image_bytes, cv2, np)
    except Exception as e:  # a corrupt photo must never break the quote
        return _unavailable(f"The photo could not be analysed ({e.__class__.__name__}).")


def _analyze(data: bytes, cv2, np) -> PhotoReading:
    img = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return _unavailable("The file could not be read as an image.")
    h, w = img.shape[:2]
    if min(h, w) < MIN_SIDE_PX:
        return _unavailable(f"The photo is too small ({w}x{h}); send one at least {MIN_SIDE_PX}px on the short side.")
    scale = WORK_PX / max(h, w)
    if scale < 1:
        img = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)

    warnings: list[str] = []
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    mean_v = float(gray.mean())
    if mean_v < 45:
        warnings.append("The photo is very dark.")
    elif mean_v > 235:
        warnings.append("The photo is overexposed.")
    if float(cv2.Laplacian(gray, cv2.CV_64F).var()) < 40:
        warnings.append("The photo looks blurry.")

    piece = _piece_mask(img, cv2, np)
    piece_share = float(piece.mean())
    stone_region = piece if 0.015 <= piece_share <= 0.9 else None
    stones, stone_note, circles = _stones(img, gray, cv2, np, warnings, stone_region)
    geo: dict = {}
    tone_piece = _appearance_piece_mask(img, cv2, np)
    if not 0.015 <= float(tone_piece.mean()) <= 0.9:
        tone_piece = piece
    tone, tones, shares, tone_note = _metal_tone(img, circles, cv2, np, warnings, geo, tone_piece, piece)

    notes = [n for n in (tone_note, stone_note) if n]
    return PhotoReading(
        available=True, metal_colour=tone, colour_confidence=CONF_PHOTO if tone else 0.0, tones=tones,
        tone_share=shares, visible_stones=stones, warnings=warnings, notes=notes,
        annotations=_annotations(img.shape[1], img.shape[0], geo, circles if stones else [], tones))


def _box(x0: float, y0: float, x1: float, y1: float, w: int, h: int) -> dict:
    """A rectangle in pixels as 0..1 fractions of the image, clipped to it."""
    x0, y0, x1, y1 = max(0.0, x0), max(0.0, y0), min(float(w), x1), min(float(h), y1)
    return {"x": round(x0 / w, 4), "y": round(y0 / h, 4), "w": round(max(0.0, x1 - x0) / w, 4), "h": round(max(0.0, y1 - y0) / h, 4)}


def _annotations(w: int, h: int, geo: dict, circles, tones: list[str]) -> list[dict]:
    """What the analysis looked at, as boxes the approval screen draws on the customer's photo."""
    out: list[dict] = []
    if "piece" in geo:
        x0, y0, x1, y1 = geo["piece"]
        out.append({"kind": "piece", "field": "piece_type", "label": "Piece (separated from the background)", **_box(x0, y0, x1, y1, w, h)})
    names = {"rose": "Rose-gold metal", "yellow": "Yellow-gold metal", "white": "White metal (white gold or silver)"}
    for tone in tones:
        if tone in geo.get("tones", {}):
            x0, y0, x1, y1 = geo["tones"][tone]
            out.append({"kind": "metal", "field": "colour", "label": names.get(tone, tone), "tone": tone, **_box(x0, y0, x1, y1, w, h)})
    if circles:
        radii = sorted(r for _x, _y, r in circles)
        median = radii[len(radii) // 2]
        centre = max(circles, key=lambda c: c[2])
        has_centre = centre[2] >= 1.6 * median and len(circles) >= 3  # clearly bigger than the rest: the likely centre stone
        for x, y, r in circles:
            is_centre = has_centre and (x, y, r) == centre
            out.append({"kind": "centre_stone" if is_centre else "stone", "field": "centre_stone" if is_centre else "side_stones",
                        "label": "Likely centre stone (the largest)" if is_centre else "Small stone", **_box(x - r, y - r, x + r, y + r, w, h)})
        if len(circles) >= 6:
            xs0, ys0 = min(x - r for x, y, r in circles), min(y - r for x, y, r in circles)
            xs1, ys1 = max(x + r for x, y, r in circles), max(y + r for x, y, r in circles)
            out.append({"kind": "stone_cluster", "field": "side_stones", "label": f"{len(circles)} small stones (halo, pavé or band)",
                        **_box(xs0, ys0, xs1, ys1, w, h)})
    return out


def verification_preview(image_bytes: bytes, annotations: list[dict]) -> bytes | None:
    """Encode the photo with category-coloured detections for independent visual review."""
    import cv2
    import numpy as np

    img = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return None
    h, w = img.shape[:2]
    scale = min(1.0, 960 / max(h, w))
    if scale < 1:
        img = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
        h, w = img.shape[:2]

    colours = {
        "piece": (80, 210, 160),
        "metal": (40, 190, 255),
        "centre_stone": (90, 90, 255),
        "stone": (255, 180, 60),
        "stone_cluster": (220, 100, 220),
    }
    for annotation in annotations:
        x0 = max(0, min(w - 1, round(float(annotation["x"]) * w)))
        y0 = max(0, min(h - 1, round(float(annotation["y"]) * h)))
        x1 = max(x0 + 1, min(w - 1, round((float(annotation["x"]) + float(annotation["w"])) * w)))
        y1 = max(y0 + 1, min(h - 1, round((float(annotation["y"]) + float(annotation["h"])) * h)))
        colour = colours.get(annotation["kind"], (255, 255, 255))
        if annotation["kind"] in ("stone", "centre_stone"):
            cv2.ellipse(img, ((x0 + x1) // 2, (y0 + y1) // 2), (max(2, (x1 - x0) // 2), max(2, (y1 - y0) // 2)),
                        0, 0, 360, colour, 2)
        else:
            cv2.rectangle(img, (x0, y0), (x1, y1), colour, 2)

    ok, encoded = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])
    return encoded.tobytes() if ok else None


def _piece_mask(img, cv2, np):
    """The piece: not the background, narrow gaps closed, largest connected component only."""
    chromatic = _chromatic_piece_mask(img, cv2, np)
    if chromatic is not None:
        return chromatic

    return _appearance_piece_mask(img, cv2, np)


def _appearance_piece_mask(img, cv2, np):
    """Include low-saturation white-metal details when reading the piece's colour."""
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)
    h, w = lab.shape[:2]
    b = max(2, int(min(h, w) * 0.05))
    border = np.concatenate([lab[:b].reshape(-1, 3), lab[-b:].reshape(-1, 3),
                             lab[:, :b].reshape(-1, 3), lab[:, -b:].reshape(-1, 3)])
    bg = np.median(border, axis=0)
    fg = (np.linalg.norm(lab - bg, axis=2) > 22).astype(np.uint8)
    # a white-gold inset between rose-gold bands is almost the colour of a white background: close the thin gaps around it
    closed = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (21, 21)))
    piece = _largest_component(closed, cv2)
    extent = _extent(piece, np)
    share = float(piece.mean())
    leaks_across_frame = bool(extent and (
        (extent[0] <= w * 0.01 and extent[2] >= w * 0.99)
        or (extent[1] <= h * 0.01 and extent[3] >= h * 0.99)))
    if share < 0.015 or share > 0.9 or leaks_across_frame:
        refined = _grabcut_piece_mask(img, cv2, np)
        refined_share = float(refined.mean())
        if 0.015 <= refined_share <= 0.9:
            return refined
    return piece


def _chromatic_piece_mask(img, cv2, np):
    """Use a connected warm-metal region when its colour separates jewellery from the background."""
    h, w = img.shape[:2]
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    hue, sat, val = (hsv[..., i] for i in range(3))
    kernel_size = max(3, int(min(h, w) * 0.015) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel_size, kernel_size))

    for min_sat in (60, 80):
        warm = (((hue <= 40) | (hue >= 165)) & (sat >= min_sat) & (val >= 45)).astype(np.uint8)
        warm = cv2.morphologyEx(warm, cv2.MORPH_CLOSE, kernel)
        n, labels, stats, _ = cv2.connectedComponentsWithStats(warm, 8)
        if n <= 1:
            continue
        index = 1 + int(stats[1:, cv2.CC_STAT_AREA].argmax())
        piece = labels == index
        extent = _extent(piece, np)
        share = float(piece.mean())
        if extent is None or share < 0.01 or share > 0.55:
            continue
        x0, y0, x1, y1 = extent
        if x1 - x0 < min(h, w) * 0.2 or y1 - y0 < min(h, w) * 0.12:
            continue
        touches_edge = x0 <= 1 or y0 <= 1 or x1 >= w - 1 or y1 >= h - 1
        if touches_edge and min_sat == 60:
            continue
        margin = max(1, int(min(h, w) * 0.015))
        grow = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (margin * 2 + 1, margin * 2 + 1))
        return cv2.dilate(piece.astype(np.uint8), grow).astype(bool)
    return None


def _largest_component(mask, cv2):
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    if n <= 1:
        return mask.astype(bool)
    biggest = 1 + int(stats[1:, cv2.CC_STAT_AREA].argmax())
    return labels == biggest


def _grabcut_piece_mask(img, cv2, np):
    h, w = img.shape[:2]
    margin = max(2, int(min(h, w) * 0.07))
    mask = np.zeros((h, w), dtype=np.uint8)
    background, foreground = np.zeros((1, 65), dtype=np.float64), np.zeros((1, 65), dtype=np.float64)
    rect = (margin, margin, w - 2 * margin, h - 2 * margin)
    cv2.setRNGSeed(42)
    cv2.grabCut(img, mask, rect, background, foreground, 3, cv2.GC_INIT_WITH_RECT)
    mask = np.isin(mask, (cv2.GC_FGD, cv2.GC_PR_FGD)).astype(np.uint8)
    size = max(3, int(min(h, w) * 0.025) | 1)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size)))
    return _largest_component(mask, cv2)


def _extent(mask, np):
    ys, xs = np.where(mask)
    return (float(xs.min()), float(ys.min()), float(xs.max()) + 1, float(ys.max()) + 1) if len(xs) else None


def _metal_tone(img, circles, cv2, np, warnings: list[str], geo: dict | None = None, piece=None,
                bounds_piece=None):
    if piece is None:
        piece = _piece_mask(img, cv2, np)
    share = float(piece.mean())
    if geo is not None:
        bounds = bounds_piece if bounds_piece is not None else piece
        bounds_share = float(bounds.mean())
        if 0.015 <= bounds_share <= 0.9 and _extent(bounds, np):
            geo["piece"] = _extent(bounds, np)
    if share < 0.015 or share > 0.9:
        warnings.append("Could not separate the piece from the background to read its colour.")
        return None, [], {}, None

    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    hue, sat, val = (hsv[..., i].astype(np.int32) for i in range(3))
    metal = piece & (val >= 60)
    for x, y, r in circles:  # diamonds are white but they are not white metal
        cv2.circle(metal.view(np.uint8), (int(x), int(y)), int(r * 1.4) + 2, 0, -1)
    if int(metal.sum()) < 200:
        warnings.append("Not enough clear metal in the photo to read its colour.")
        return None, [], {}, None

    warm_rose = metal & (sat >= WHITE_MAX_SAT) & ((hue <= ROSE_MAX_HUE) | ((hue >= ROSE_MIN_HUE_PINK) & (sat <= 110)))
    warm_yellow = metal & (sat >= 40) & (hue >= YELLOW_HUES[0]) & (hue <= YELLOW_HUES[1])
    white = metal & (sat < WHITE_MAX_SAT) & (val >= 120)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))  # drop speckle (specular highlights, noise)
    opened = {name: cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_OPEN, kernel)
              for name, m in (("rose", warm_rose), ("yellow", warm_yellow), ("white", white))}
    counts = {name: int(m.sum()) for name, m in opened.items()}
    if geo is not None:
        geo["tones"] = {name: e for name, m in opened.items() if int(m.sum()) >= 200 and (e := _extent(m.astype(bool), np))}
    classified = sum(counts.values())
    if classified < 0.4 * int(metal.sum()) or classified < 200:
        warnings.append("The colours in the photo do not look like gold or white metal.")
        return None, [], {}, None

    shares = {k: round(v / classified, 2) for k, v in counts.items()}
    warm = "rose" if counts["rose"] >= counts["yellow"] else "yellow"
    warm_share = shares["rose"] + shares["yellow"]
    names = {"yellow": "yellow gold", "rose": "rose gold", "white": "white gold or silver-coloured metal"}
    if warm_share >= SINGLE_TONE_SHARE:
        return warm, [warm], shares, f"The metal looks like {names[warm]} (lighting can change this; please confirm)."
    if shares["white"] >= SINGLE_TONE_SHARE:
        return "white", ["white"], shares, f"The metal looks like {names['white']} (lighting can change this; please confirm)."
    if warm_share >= SECOND_TONE_SHARE and shares["white"] >= SECOND_TONE_SHARE:
        return ("two_tone", [warm, "white"], shares,
                f"The metal looks two-tone: {names[warm]} together with white-gold parts. Please confirm.")
    warnings.append("The metal colour in the photo is mixed or unclear.")
    return None, [], shares, None


def _stones(img, gray, cv2, np, warnings: list[str], piece_mask=None):
    """Count small round or near-round stones: Hough circles plus contours, duplicates suppressed."""
    short = min(gray.shape[:2])
    min_r, max_r = max(3, int(short * MIN_RADIUS_RATIO)), max(5, int(short * MAX_RADIUS_RATIO))
    found: list[tuple[float, float, float]] = []
    circles = cv2.HoughCircles(cv2.medianBlur(gray, 5), cv2.HOUGH_GRADIENT, dp=1.2, minDist=max(min_r, 4),
                               param1=80, param2=22, minRadius=min_r, maxRadius=max_r)
    if circles is not None:
        found += [(float(x), float(y), float(r)) for x, y, r in circles[0]]
    enhanced = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8)).apply(gray)
    thresh = cv2.adaptiveThreshold(cv2.GaussianBlur(enhanced, (5, 5), 0), 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                   cv2.THRESH_BINARY_INV, 15, 3)
    k = np.ones((3, 3), np.uint8)
    cleaned = cv2.morphologyEx(cv2.morphologyEx(thresh, cv2.MORPH_OPEN, k, iterations=2), cv2.MORPH_CLOSE, k)
    contours, _ = cv2.findContours(cleaned, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    lo, hi = np.pi * min_r**2, np.pi * max_r**2
    for cnt in contours:
        area, per = cv2.contourArea(cnt), cv2.arcLength(cnt, True)
        if area < lo or area > hi or per == 0 or 4 * np.pi * area / per**2 < 0.55:
            continue
        (x, y), r = cv2.minEnclosingCircle(cnt)
        found.append((float(x), float(y), float(r)))
    kept: list[tuple[float, float, float]] = []
    for x, y, r in found:
        if not any(((x - kx) ** 2 + (y - ky) ** 2) ** 0.5 <= (r + kr) / 2 * (1 + DUPLICATE_RATIO) for kx, ky, kr in kept):
            kept.append((x, y, r))
    if piece_mask is not None and kept:
        outside = np.where(piece_mask, 0, 1).astype(np.uint8)
        distance = cv2.distanceTransform(outside, cv2.DIST_L2, 3)
        short = min(gray.shape[:2])
        kept = [(x, y, r) for x, y, r in kept
                if 0 <= int(y) < distance.shape[0] and 0 <= int(x) < distance.shape[1]
                and distance[int(y), int(x)] <= max(r * 2, short * 0.035)]
    n = len(kept)
    if n == 0:
        return 0, "No small stones were detected in the photo.", kept
    if n > MAX_PLAUSIBLE_STONES:
        warnings.append("Too many detections to be reliable stones (likely reflections or engraving).")
        return None, None, []
    return n, f"About {n} small stone{'s' if n != 1 else ''} visible (hidden or very small ones are not counted).", kept
