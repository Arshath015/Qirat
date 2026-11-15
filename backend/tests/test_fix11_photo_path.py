"""Fix 11: "Photo not available" - the stored path had Windows backslashes and the lookup split on '/' only."""
from tests.test_api import JW, client, pending_quote, start  # noqa: F401  (client is a fixture)

BS = chr(92)


def test_the_jeweller_can_load_a_photo_by_a_stored_windows_path_or_a_plain_name(client):
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 50
    case = start(client, "18K rose gold ring")
    hdr = {"X-Case-Token": case["access_token"]}
    r = client.post(f"/api/cases/{case['case_id']}/reply", data={"text": "size 12", "consent": "true"}, headers=hdr,
                    files={"image": ("a.png", png, "image/png")})
    assert r.status_code == 200
    client.post(f"/api/cases/{case['case_id']}/reply", data={"text": "no budget in mind"}, headers=hdr)
    qid = pending_quote(client)
    stored = client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()["spec"]["reference_images"][0]
    assert BS not in stored  # new uploads are stored with forward slashes on every OS
    name = stored.rsplit("/", 1)[-1]
    for form in (name, "var" + BS + "media" + BS + "uploads" + BS + name):  # the page sends a bare name or a stored Windows path
        url = "/api/jeweller/uploads/" + form.replace(BS, "%5C").replace("/", "%2F")
        assert client.get(url, headers=JW).status_code == 200, form
    assert client.get("/api/jeweller/uploads/..%5C..%5Cdev.db", headers=JW).status_code == 404  # still no path escape


def test_retention_does_not_purge_a_fresh_photo_and_matches_either_path_spelling(ctx, db):
    from datetime import timedelta

    from app.db.models import Case
    from app.planner.loop import start_case
    from app.privacy.retention import purge_expired

    p = ctx.media_dir / "uploads" / "x.png"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 50)
    st = start_case(ctx, "18K rose gold ring size 12", image_path=p.as_posix())
    assert purge_expired(ctx)["photos"] == 0 and p.exists()  # nothing expires minutes after the upload
    case = db.get(Case, st.case_id)
    case.photos_json = [{"path": str(p), "expires_at": (ctx.now() - timedelta(seconds=1)).isoformat()}]  # backslash spelling
    case.spec_json = {"reference_images": [p.as_posix()]}  # ...while the spec holds the forward-slash one
    assert purge_expired(ctx)["photos"] == 1 and not p.exists()
    assert db.get(Case, st.case_id).spec_json["reference_images"] == []
