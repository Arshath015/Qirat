"""Regenerate data/fixtures/catalog/SOURCES.md from app/seed_catalog.py (run from backend/ after the catalog changes)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.seed_catalog import CATALOG, CATALOG_DIR  # noqa: E402

rows = "\n".join(f"| {sku} | [{pid}](https://www.pexels.com/photo/{pid}/) | {en} |"
                 for sku, pid, _p, _k, _c, _w, _mk, _st, en, _ar, _at in CATALOG)
text = f"""# Catalog photo sources

All {len(CATALOG)} photos in this folder come from **Pexels** (https://www.pexels.com), found with Pexels' public search
(rose gold ring, gold ring with diamonds, yellow gold necklace, gold bangle, diamond stud earrings, gold pendant, white gold ring,
emerald ring gold, ruby ring gold, gold chain necklace, sapphire ring, gold bracelet, gold hoop earrings and a few follow-ups)
and downloaded from the Pexels image CDN. No retailer photos, no Google Images, no Unsplash images.

## Files

- `raw/<SKU>.jpg`: the untouched downloads (900px wide; one is 1600px). Keep these: the catalog images can be rebuilt from them.
- `<SKU>.jpg`: what the app shows. Each raw photo is cut out from its background (rembg, model `isnet-general-use`), then the
  piece is centred on one plain light-grey backdrop, 800x800, same padding, soft contact shadow, so the 50 pieces read as one
  catalog. This is a modification of the original photos, which the Pexels License allows. A few raw photos were cropped to the
  piece first (listed in `scripts/normalize_catalog_images.py`).
- Rebuild: `python scripts/fetch_catalog_images.py` (raw), then `scripts/normalize_catalog_images.py` (needs rembg, see its header),
  then `python scripts/write_catalog_sources.py` (this file).
- Photos that show a hand or a neck were replaced with product-only photos of the same kind of piece.

## License (as stated by Pexels, https://www.pexels.com/license/)

The Pexels License: photos are free to use, including commercially, and attribution is not required. They may be modified.
Not allowed: selling unaltered copies, implying endorsement by a person or brand shown, or redistributing the photos on competing
stock-photo platforms.

Re-check the license page before the demo: it is Pexels' text, not ours, and it can change. Photographer names were not recorded
here (attribution is optional under this license); each link below opens the photo's page, which names the photographer.

The specs in `app/seed_catalog.py` (weights, karats, stone counts and sizes, making charges) are invented for the demo from what
each photo shows. They are not real stock, and a photo cannot show karat or carat weight.

| SKU | Pexels photo | Piece |
|---|---|---|
{rows}
"""
(ROOT / CATALOG_DIR / "SOURCES.md").write_text(text, encoding="utf-8")
print("wrote SOURCES.md for", len(CATALOG), "pieces")
