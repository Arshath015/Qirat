"""Local-only endpoint for saving manually selected development chat recordings."""
from __future__ import annotations

import base64
import binascii
import ipaddress
import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

router = APIRouter()
RECORDINGS_DIR = Path(__file__).resolve().parents[3] / "test-conversations"
_IMAGE_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
_MAX_IMAGE_BYTES = 12 * 1024 * 1024
_MAX_TOTAL_IMAGE_BYTES = 64 * 1024 * 1024
_MAX_RECORDING_BYTES = 100 * 1024 * 1024


class TestRecording(BaseModel):
    version: int = Field(ge=1, le=1)
    case_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    recorded_at: str
    conversation: dict[str, Any]
    messages: list[dict[str, Any]]
    capture_errors: list[str] = Field(default_factory=list)
    issue_note: str | None = Field(default=None, max_length=4000)


def _client_is_local(request: Request) -> bool:
    host = request.client.host if request.client else ""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _materialize_images(value: Any) -> tuple[Any, list[tuple[str, bytes]]]:
    images: list[tuple[str, bytes]] = []
    total_bytes = 0

    def visit(item: Any) -> Any:
        nonlocal total_bytes
        if isinstance(item, list):
            return [visit(child) for child in item]
        if not isinstance(item, dict):
            return item

        result: dict[str, Any] = {}
        for key, child in item.items():
            if key.endswith("_data_url"):
                if not isinstance(child, str):
                    raise HTTPException(400, f"Invalid embedded image at {key}.")
                header, separator, encoded = child.partition(",")
                media_type = header.removeprefix("data:").removesuffix(";base64")
                extension = _IMAGE_TYPES.get(media_type)
                if not separator or not header.endswith(";base64") or extension is None:
                    raise HTTPException(400, f"Unsupported embedded image type at {key}.")
                if len(encoded) > (_MAX_IMAGE_BYTES * 4 // 3) + 8:
                    raise HTTPException(413, "A recorded image exceeds the 12 MB limit.")
                try:
                    data = base64.b64decode(encoded, validate=True)
                except (binascii.Error, ValueError):
                    raise HTTPException(400, f"Invalid base64 image data at {key}.") from None
                if len(data) > _MAX_IMAGE_BYTES:
                    raise HTTPException(413, "A recorded image exceeds the 12 MB limit.")
                total_bytes += len(data)
                if total_bytes > _MAX_TOTAL_IMAGE_BYTES:
                    raise HTTPException(413, "Recorded images exceed the 64 MB total limit.")
                image_name = f"image-{len(images) + 1:03d}.{extension}"
                relative_path = f"images/{image_name}"
                images.append((relative_path, data))
                result[key.removesuffix("_data_url") + "_file"] = relative_path
            else:
                result[key] = visit(child)
        return result

    return visit(value), images


def _file_references(value: Any) -> list[str]:
    if isinstance(value, list):
        return [path for child in value for path in _file_references(child)]
    if not isinstance(value, dict):
        return []
    paths = [child for key, child in value.items() if key.endswith("_file") and isinstance(child, str)]
    return paths + [path for child in value.values() for path in _file_references(child)]


def _markdown(recording: dict[str, Any]) -> str:
    lines = [
        "# Recorded test conversation",
        "",
        f"- Case: `{recording['case_id']}`",
        f"- Recorded at: `{recording['recorded_at']}`",
        f"- State: `{json.dumps(recording['conversation'], ensure_ascii=False)}`",
        "",
    ]
    issue_note = (recording.get("issue_note") or "").strip()
    if issue_note:
        lines.extend(("## Issue note", "", issue_note, ""))
    for index, message in enumerate(recording["messages"], start=1):
        role = "Customer" if message.get("direction") == "in" else "Assistant"
        lines.extend((f"## {index}. {role}", ""))
        if message.get("kind"):
            lines.extend((f"Kind: `{message['kind']}`", ""))
        if message.get("body"):
            lines.extend((str(message["body"]), ""))
        if message.get("quote") or message.get("options"):
            card = {key: message[key] for key in ("quote", "options") if message.get(key)}
            lines.extend(("```json", json.dumps(card, ensure_ascii=False, indent=2), "```", ""))
        for path in _file_references(message):
            lines.extend((f"![Conversation image]({path})", ""))
    if recording["capture_errors"]:
        lines.extend(("## Image capture warnings", ""))
        lines.extend(f"- {error}" for error in recording["capture_errors"])
        lines.append("")
    return "\n".join(lines)


@router.post("/test-recordings", status_code=201)
def save_test_recording(recording: TestRecording, request: Request):
    settings = request.app.state.settings
    if not settings.test_recorder_enabled or not _client_is_local(request):
        raise HTTPException(404, "Local test recording is disabled.")

    if len(recording.model_dump_json().encode("utf-8")) > _MAX_RECORDING_BYTES:
        raise HTTPException(413, "The conversation recording exceeds the 100 MB limit.")
    content, images = _materialize_images(recording.model_dump(mode="json"))
    now = datetime.now().astimezone()
    folder_name = f"{now:%Y%m%d-%H%M%S}-{recording.case_id}-{uuid.uuid4().hex[:8]}"
    destination = RECORDINGS_DIR / folder_name
    (destination / "images").mkdir(parents=True, exist_ok=False)
    for relative_path, data in images:
        (destination / relative_path).write_bytes(data)

    (destination / "recording.json").write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
    (destination / "conversation.md").write_text(_markdown(content), encoding="utf-8")
    latest = {
        "case_id": recording.case_id,
        "recorded_at": recording.recorded_at,
        "directory": folder_name,
    }
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    (RECORDINGS_DIR / "latest.json").write_text(json.dumps(latest, indent=2), encoding="utf-8")
    return {
        "saved_to": str(destination.resolve()),
        "markdown": str((destination / "conversation.md").resolve()),
        "recording": str((destination / "recording.json").resolve()),
        "image_count": len(images),
        "capture_errors": recording.capture_errors,
    }
