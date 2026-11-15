"""Download the catalog photos listed in app/seed_catalog.py from the Pexels image CDN into data/fixtures/catalog/raw/.

    python scripts/fetch_catalog_images.py          # run from backend/, only fetches what is missing

The photos are committed, so this only needs to run to rebuild the folder. Each photo id was picked from the public Pexels
search pages (not the API). Nothing here runs at request time or in the tests.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.seed_catalog import CATALOG, CATALOG_DIR  # noqa: E402


WIDTH: dict[str, int] = {}  # per-SKU width override when a tight crop needs a larger source


def main() -> int:
    out = ROOT / CATALOG_DIR / "raw"  # untouched downloads; normalize_catalog_images.py makes the catalog versions
    out.mkdir(parents=True, exist_ok=True)
    bad = []
    manifest = {}
    for sku, pid, *_ in CATALOG:
        dest = out / f"{sku}.jpg"
        if dest.exists() and dest.stat().st_size > 10_000:
            manifest[sku] = {"pexels_id": pid, "raw_sha256": hashlib.sha256(dest.read_bytes()).hexdigest()}
            continue
        url = f"https://images.pexels.com/photos/{pid}/pexels-photo-{pid}.jpeg?auto=compress&cs=tinysrgb&w={WIDTH.get(sku, 900)}"
        subprocess.run(["curl", "-s", "-L", "--max-time", "60", "-A", "Mozilla/5.0", "-o", str(dest), url], check=False)
        if not dest.exists() or dest.read_bytes()[:3] != b"\xff\xd8\xff":  # must be a JPEG, not an error page
            bad.append(sku)
            dest.unlink(missing_ok=True)
        else:
            manifest[sku] = {"pexels_id": pid, "raw_sha256": hashlib.sha256(dest.read_bytes()).hexdigest()}
    # which Pexels photo each raw file is: a test fails if a SKU's photo id changes but its raw file is not re-fetched
    (out.parent / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print("failed:" if bad else "all photos present", ", ".join(bad))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
