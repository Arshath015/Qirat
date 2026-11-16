"""The sample stock catalog photos (seed data, not customer uploads, so they are public like the quote previews).

    GET /api/catalog/SKU-1001.jpg?v=<version>

Caching: the URLs the API hands out carry ``?v=`` (the file's modified time and size), so a replaced photo is a NEW url and the
browser can cache each version for a long time. A request without ``?v=`` (an old link) or with a different one is always
revalidated (If-None-Match against the file's ETag: 304 when unchanged, the new picture when not) instead of being served from the browser's cache, so a stale picture can never stick.
"""
from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response

from app.seed_catalog import CATALOG_DIR

router = APIRouter()
ROOT = Path(__file__).resolve().parents[2]  # backend/
_NAME = re.compile(r"^SKU-[A-Za-z0-9-]{1,20}\.jpg$")


def _version(path: Path) -> str:
    st = path.stat()
    return f"{st.st_mtime_ns:x}-{st.st_size:x}"


def catalog_url(image_path: str | None) -> str | None:
    """URL for a stock piece's photo (versioned), or None when it has none or the file is missing."""
    if not image_path:
        return None
    name = image_path.replace(chr(92), "/").rsplit("/", 1)[-1]
    path = ROOT / CATALOG_DIR / name
    if not (_NAME.match(name) and path.is_file()):
        return None
    return f"/api/catalog/{name}?v={_version(path)}"


@router.get("/catalog/{name}")
def catalog_photo(name: str, request: Request, v: str | None = None):
    if not _NAME.match(name):
        raise HTTPException(404, "Not found.")
    path = ROOT / CATALOG_DIR / name
    if not path.is_file():
        raise HTTPException(404, "Not found.")
    current = v is not None and v == _version(path)
    # a versioned url that matches the file is immutable; anything else must be revalidated against the ETag below
    cache = "public, max-age=31536000, immutable" if current else "no-cache"
    etag = f'"{_version(path)}"'
    if etag in [t.strip() for t in request.headers.get("if-none-match", "").split(",")]:
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": cache})  # unchanged: nothing re-sent
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": cache, "ETag": etag})
