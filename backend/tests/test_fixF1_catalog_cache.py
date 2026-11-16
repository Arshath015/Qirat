"""A replaced catalog photo must never stay stuck in the browser's cache (the chat showed a stale SKU-1001 image)."""
import os
import re
import shutil

import pytest

import app.api.catalog as catalog
from app.seed_catalog import CATALOG_DIR
from tests.test_api import client  # noqa: F401  (client is a fixture)

SRC = catalog.ROOT / CATALOG_DIR / "SKU-1001.jpg"


@pytest.fixture
def photos(tmp_path, monkeypatch):
    """A private copy of the catalog folder, so a test can replace a photo."""
    root = tmp_path / "backend"
    (root / CATALOG_DIR).mkdir(parents=True)
    shutil.copy(SRC, root / CATALOG_DIR / "SKU-1001.jpg")
    monkeypatch.setattr(catalog, "ROOT", root)
    return root / CATALOG_DIR / "SKU-1001.jpg"


def versioned(url):
    return re.search(r"\?v=(.+)$", url).group(1)


def test_the_url_changes_when_the_photo_is_replaced(photos):
    before = catalog.catalog_url("data/fixtures/catalog/SKU-1001.jpg")
    assert catalog.catalog_url("data/fixtures/catalog/SKU-1001.jpg") == before  # stable while the file is unchanged
    photos.write_bytes(photos.read_bytes() + b"\x00")  # a different file under the same name
    os.utime(photos, ns=(photos.stat().st_atime_ns, photos.stat().st_mtime_ns + 5_000_000_000))
    after = catalog.catalog_url("data/fixtures/catalog/SKU-1001.jpg")
    assert after != before and versioned(after) != versioned(before)  # a new URL: the browser cannot reuse the old picture


def test_a_matching_version_is_cached_long_anything_else_is_revalidated(client, photos):
    url = catalog.catalog_url("data/fixtures/catalog/SKU-1001.jpg")
    r = client.get(url)
    assert r.status_code == 200 and r.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert r.headers["etag"] and r.headers["last-modified"]
    for stale in ("/api/catalog/SKU-1001.jpg", "/api/catalog/SKU-1001.jpg?v=old-1"):  # an old link, or an out-of-date version
        r = client.get(stale)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache", stale  # revalidate, never silently reuse


def test_revalidation_answers_304_until_the_file_changes_then_sends_the_new_picture(client, photos):
    first = client.get("/api/catalog/SKU-1001.jpg")
    etag = first.headers["etag"]
    assert client.get("/api/catalog/SKU-1001.jpg", headers={"If-None-Match": etag}).status_code == 304  # unchanged: nothing re-sent
    new = b"\xff\xd8\xff" + b"replaced" * 50
    photos.write_bytes(new)
    os.utime(photos, ns=(photos.stat().st_atime_ns, photos.stat().st_mtime_ns + 5_000_000_000))
    again = client.get("/api/catalog/SKU-1001.jpg", headers={"If-None-Match": etag})
    assert again.status_code == 200 and again.content == new and again.headers["etag"] != etag  # the new picture, not the old


def test_every_photo_url_the_api_hands_out_is_versioned(client):
    from app.api.views import bundle_view  # noqa: F401  (the views use catalog_url for matches, bundle options and offers)
    import app.api.views as views
    assert views.catalog_url is catalog.catalog_url
    assert all("?v=" in catalog.catalog_url(f"x/SKU-{n}.jpg") for n in ("1001", "1002", "4009"))
