"""Customer-facing endpoints (web chat). Public by design; WhatsApp later calls the same functions."""
from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path

import secrets

from fastapi import APIRouter, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse

from app.db.models import Case, Customer, Inbox
from app.planner.loop import customer_reply, start_case

from .deps import CtxDep
from .views import case_view

router = APIRouter()
_ALLOWED = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
MAX_IMAGE_BYTES = 8 * 1024 * 1024


async def _save_image(ctx, upload: UploadFile | None) -> str | None:
    if upload is None or not upload.filename:
        return None
    ext = _ALLOWED.get(upload.content_type or "")
    if ext is None:
        raise HTTPException(415, "Photos must be JPEG, PNG or WebP.")
    data = await upload.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "Photo is larger than 8 MB.")
    folder = ctx.media_dir / "uploads"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex}.{ext}"
    path.write_bytes(data)
    return path.as_posix()  # forward slashes on every OS: Windows backslashes broke the jeweller's photo lookup


def _authorised(ctx, case_id: str, token: str | None) -> Case:
    """Cases have sequential ids, so every customer call needs the case's secret token."""
    case = ctx.session.get(Case, case_id)
    if case is None or not token or not case.access_token or not secrets.compare_digest(token, case.access_token):
        raise HTTPException(404, "Unknown case.")  # 404 either way: do not reveal which ids exist
    return case


@router.post("/cases")
async def create_case(text: str = Form(""), language: str | None = Form(None), consent: bool = Form(False),
                      phone: str | None = Form(None), image: UploadFile | None = File(None), ctx=CtxDep):
    """Start a request. Photos and phone numbers are personal data: they are only accepted with consent
    and are deleted after the configured retention period."""
    has_image = image is not None and bool(image.filename)
    if (has_image or phone) and not consent:
        raise HTTPException(400, "Consent is required to store a photo or phone number.")
    if not text.strip() and not has_image:
        raise HTTPException(400, "Send a description, a photo, or both.")
    image_path = await _save_image(ctx, image)
    customer_id = None
    if phone:
        now = ctx.now()
        customer_id = f"CU-{uuid.uuid4().hex[:8]}"
        ctx.session.add(Customer(id=customer_id, phone=phone[:32], consent_at=now,
                                 phone_expires_at=now + timedelta(days=ctx.settings.retention_days),
                                 language=language or "en", created_at=now))
    state = start_case(ctx, text, language=language, image_path=image_path, customer_id=customer_id)
    case = ctx.session.get(Case, state.case_id)
    return {**case_view(ctx, case), "access_token": case.access_token}


@router.post("/cases/{case_id}/reply")
async def reply(case_id: str, text: str = Form(""), consent: bool = Form(False),
                image: UploadFile | None = File(None), x_case_token: str | None = Header(default=None), ctx=CtxDep):
    _authorised(ctx, case_id, x_case_token)
    if image is not None and image.filename and not consent:
        raise HTTPException(400, "Consent is required to store a photo.")
    if not text.strip() and not (image is not None and image.filename):
        raise HTTPException(400, "Send a message, a photo, or both.")
    image_path = await _save_image(ctx, image)
    customer_reply(ctx, case_id, text, image_path=image_path)
    return case_view(ctx, ctx.session.get(Case, case_id))


@router.get("/cases/{case_id}")
def get_case(case_id: str, x_case_token: str | None = Header(default=None), ctx=CtxDep):
    return case_view(ctx, _authorised(ctx, case_id, x_case_token))


@router.post("/cases/{case_id}/accept")
def accept(case_id: str, quote_id: str | None = None, x_case_token: str | None = Header(default=None), ctx=CtxDep):
    """The customer accepts the quote they were sent; the shop stops re-pricing and chasing. When two options were sent
    (a custom and a stock quote) ``quote_id`` says which one."""
    from app.planner.loop import advance, load_state
    from app.watcher.reprice import accept_quote
    _authorised(ctx, case_id, x_case_token)
    try:
        accept_quote(ctx, case_id, quote_id)
    except ValueError as e:
        raise HTTPException(409, str(e))
    if load_state(ctx, case_id)[1].bundle_id:
        advance(ctx, case_id)  # the accepted option's job ticket is opened
    return case_view(ctx, ctx.session.get(Case, case_id))


@router.get("/cases/{case_id}/photo/{message_id}")
def customer_photo(case_id: str, message_id: int, x_case_token: str | None = Header(default=None), ctx=CtxDep):
    """The photo a customer sent, shown back to them in the chat. Needs the case's secret token (uploads are otherwise jeweller-only)."""
    _authorised(ctx, case_id, x_case_token)
    row = ctx.session.get(Inbox, message_id)
    if row is None or row.case_id != case_id or not row.image_path or not Path(row.image_path).is_file():
        raise HTTPException(404, "Not found.")
    return FileResponse(row.image_path, headers={"Cache-Control": "private, max-age=3600"})


@router.get("/media/{path:path}")
def media(path: str, ctx=CtxDep):
    root = ctx.media_dir.resolve()
    target = (root / path).resolve()
    # Public files only: previews and quote PDFs live in unguessable folders/names; uploads are jeweller-only.
    allowed = any(target.is_relative_to(root / d) for d in ("previews", "quotes"))
    if not allowed or not target.is_file():
        raise HTTPException(404, "Not found.")
    return FileResponse(target)


@router.get("/assets/demo_ring.glb")
def demo_glb():
    from app.preview.render import FIXTURE_GLB
    if not Path(FIXTURE_GLB).exists():
        raise HTTPException(404, "Not found.")
    return FileResponse(FIXTURE_GLB, media_type="model/gltf-binary")
