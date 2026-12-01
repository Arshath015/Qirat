import base64
import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.api import test_recording
from app.api.main import create_app
from app.config import Settings


def _client(tmp_path, *, enabled=True, client_host="127.0.0.1"):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'recording.db'}",
        media_dir=str(tmp_path / "media"),
        llm_provider="fake",
        test_recorder_enabled=enabled,
    )
    app = create_app(settings)
    return TestClient(app, client=(client_host, 50000))


def _payload():
    png = base64.b64encode(b"\x89PNG\r\n\x1a\nimage-bytes").decode("ascii")
    return {
        "version": 1,
        "case_id": "C-2026-0012",
        "recorded_at": "2026-11-25T12:00:00Z",
        "conversation": {"waiting": "customer", "pending_fields": ["confirm"]},
        "issue_note": "Customer mentioned two stone types; assistant chose one without asking.",
        "messages": [
            {"direction": "in", "kind": "message", "body": "I want this design",
             "photo_data_url": f"data:image/png;base64,{png}"},
            {"direction": "out", "kind": "quote", "body": "Quote details",
             "quote": {"ref": "Q-1", "total_low": "1000"}},
            {"direction": "out", "options": [
                {"sku": "SKU-1", "image_data_url": f"data:image/png;base64,{png}"},
            ]},
        ],
        "capture_errors": [],
    }


def test_local_recorder_saves_transcript_cards_and_images_into_project_folder(tmp_path, monkeypatch):
    root = tmp_path / "test-conversations"
    monkeypatch.setattr(test_recording, "RECORDINGS_DIR", root)

    with _client(tmp_path) as client:
        response = client.post("/api/test-recordings", json=_payload())

    assert response.status_code == 201, response.text
    result = response.json()
    folder = Path(result["saved_to"])
    assert folder.parent == root
    saved = json.loads((folder / "recording.json").read_text(encoding="utf-8"))
    transcript = (folder / "conversation.md").read_text(encoding="utf-8")
    assert saved["messages"][0]["photo_file"] == "images/image-001.png"
    assert saved["messages"][1]["quote"]["ref"] == "Q-1"
    assert saved["messages"][2]["options"][0]["image_file"] == "images/image-002.png"
    expected_image = b"\x89PNG\r\n\x1a\nimage-bytes"
    assert (folder / "images" / "image-001.png").read_bytes() == expected_image
    assert (folder / "images" / "image-002.png").read_bytes() == expected_image
    assert "I want this design" in transcript and "Quote details" in transcript
    assert saved["issue_note"] in transcript
    assert json.loads((root / "latest.json").read_text(encoding="utf-8"))["directory"] == folder.name
    assert result["image_count"] == 2


def test_local_recorder_is_disabled_by_default_and_rejects_non_loopback_clients(tmp_path):
    payload = _payload()
    with _client(tmp_path, enabled=False) as client:
        assert client.post("/api/test-recordings", json=payload).status_code == 404
    with _client(tmp_path, enabled=True, client_host="192.0.2.10") as client:
        assert client.post("/api/test-recordings", json=payload).status_code == 404


def test_recorder_rejects_unsupported_embedded_image_types(tmp_path, monkeypatch):
    root = tmp_path / "test-conversations"
    monkeypatch.setattr(test_recording, "RECORDINGS_DIR", root)
    payload = _payload()
    payload["messages"][0]["photo_data_url"] = "data:image/svg+xml;base64,PHN2Zy8+"

    with _client(tmp_path) as client:
        response = client.post("/api/test-recordings", json=payload)

    assert response.status_code == 400
    assert not root.exists()
