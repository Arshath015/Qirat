"""The Qirat logo and favicon files exist, at the sizes the page says, and index.html links them."""
import json
import struct
from pathlib import Path

from PIL import Image

PUB = Path(__file__).resolve().parents[2] / "frontend" / "public"
INDEX = PUB.parent / "index.html"


def test_the_main_logo_is_a_512_px_transparent_png():
    im = Image.open(PUB / "logo.png")
    assert im.size == (512, 512) and im.mode == "RGBA"
    alpha = im.getchannel("A")
    assert alpha.getextrema() == (0, 255) and alpha.getpixel((2, 2)) == 0  # transparent corners, solid artwork
    assert alpha.getbbox() is not None and (PUB / "logo.png").stat().st_size > 20_000


def test_the_logo_has_no_yellow_or_red_halo_left_around_the_artwork():
    """The export carried semi-transparent yellow and red pixels around the shape. In the cleaned file every edge pixel that can
    be seen (alpha >= 64) is the artwork's own gold or its darker gold outline: red >= green >= blue, never red or lemon noise."""
    px = Image.open(PUB / "logo.png").convert("RGBA")
    seen = [(r, g, b) for r, g, b, a in px.get_flattened_data() if 64 <= a < 255]
    assert len(seen) > 500  # there is an edge to check
    noise = [c for c in seen if not (c[0] >= c[1] * 0.92 and c[1] >= c[2] * 0.92)]
    assert len(noise) / len(seen) < 0.02, (len(noise), len(seen))


def test_every_icon_exists_at_its_stated_size():
    for name, size in (("favicon-32.png", 32), ("apple-touch-icon.png", 180), ("icon-192.png", 192), ("icon-512.png", 512)):
        assert Image.open(PUB / name).size == (size, size), name
    ico = (PUB / "favicon.ico").read_bytes()
    reserved, kind, count = struct.unpack("<HHH", ico[:6])
    assert (reserved, kind, count) == (0, 1, 3)  # an .ico holding 16, 32 and 48 px
    sizes = sorted(ico[6 + 16 * i] or 256 for i in range(count))
    assert sizes == [16, 32, 48]


def test_index_html_links_the_icons_and_the_manifest_names_them():
    html = INDEX.read_text(encoding="utf-8")
    for href in ("/favicon.ico?v=2", "/favicon-32.png?v=2", "/apple-touch-icon.png?v=2", "/site.webmanifest"):
        assert f'href="{href}"' in html, href
    manifest = json.loads((PUB / "site.webmanifest").read_text(encoding="utf-8"))
    assert [i["src"] for i in manifest["icons"]] == ["/icon-192.png", "/icon-512.png"]
    for icon in manifest["icons"]:
        assert (PUB / icon["src"].lstrip("/")).is_file()
