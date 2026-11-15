"""The sample stock catalog photos (seed data, not customer uploads, so they are public like the quote previews).

    GET /api/catalog/SKU-1001.jpg
"""
from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.seed_catalog import CATALOG_DIR

router = APIRouter()
ROOT = Path(__file__).resolve().parents[2]  # backend/
_NAME = re.compile(r"^SKU-[A-Za-z0-9-]{1,20}\.jpg$")


def catalog_url(image_path: str | None) -> str | None:
    """URL for a stock piece's photo, or None when it has none or the file is missing."""
    if not image_path:
        return None
    name = image_path.replace(chr(92), "/").rsplit("/", 1)[-1]
    return f"/api/catalog/{name}" if _NAME.match(name) and (ROOT / CATALOG_DIR / name).is_file() else None


@router.get("/catalog/{name}")
def catalog_photo(name: str):
    if not _NAME.match(name):
        raise HTTPException(404, "Not found.")
    path = ROOT / CATALOG_DIR / name
    if not path.is_file():
        raise HTTPException(404, "Not found.")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})
