"""render_preview support: provider interface, offline illustration, ComfyUI client, timeout runner.

A preview is an illustration, always labelled as one, and it never blocks a quote: the runner has a
hard timeout and converts every failure into a status instead of an exception.

The ComfyUI client is ported from SpecVision AI's comfyui_provider.py (upload -> queue -> poll -> view).
"""
from __future__ import annotations

import time
import uuid
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from pathlib import Path

import httpx
from pydantic import BaseModel

from app.config import Settings
from app.spec.schema import Spec

LABEL_EN = "Illustration only: not the final piece"
LABEL_AR = "رسم توضيحي فقط، وليس القطعة النهائية"
FIXTURE_GLB = Path(__file__).resolve().parents[2] / "data" / "fixtures" / "offline_demo_ring.glb"
NEGATIVE_PROMPT = "blurry, deformed, extra fingers, text, watermark, low quality, cartoon, distorted metal"
_COLOURS = {"yellow": "#D4AF37", "white": "#E5E4E2", "rose": "#B76E79"}


class PreviewProviderError(Exception):
    pass


class PreviewProvider(ABC):
    name = "unknown"

    @abstractmethod
    def generate(self, prompt: str, reference: bytes | None, spec: Spec) -> tuple[bytes, str]:
        """Return (image bytes, mime type) or raise PreviewProviderError."""


def build_prompt(spec: Spec) -> str:
    bits = [spec.colour.value, f"{spec.karat.value}K" if spec.karat.present else None, spec.metal.value or "gold",
            spec.piece_type.value or "jewellery piece"]
    stones = [f"{s.carat_each or ''} {s.type}".strip() for s in (spec.stones.value or []) if s.role == "center"]
    text = " ".join(str(b) for b in bits if b)
    if stones:
        text += f" set with {', '.join(stones)}"
    return f"studio product photo of a {text}, soft light, white background, high detail"


class OfflineDemoProvider(PreviewProvider):
    """No dependencies, no GPU: a simple SVG ring/piece illustration in the requested metal colour."""

    name = "offline_demo"

    def generate(self, prompt, reference, spec):
        fill = _COLOURS.get(spec.colour.value or "yellow", _COLOURS["yellow"])
        stone = "#9AD0F5" if spec.stones.present else "none"
        piece = spec.piece_type.value or "piece"
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 400" width="400" height="400">'
            '<rect width="400" height="400" fill="#f6f3ee"/>'
            f'<ellipse cx="200" cy="230" rx="95" ry="95" fill="none" stroke="{fill}" stroke-width="26"/>'
            f'<circle cx="200" cy="128" r="26" fill="{stone}" stroke="{fill}" stroke-width="6"/>'
            f'<text x="200" y="360" font-family="sans-serif" font-size="15" text-anchor="middle" fill="#555">'
            f'{LABEL_EN} ({piece})</text></svg>')
        return svg.encode("utf-8"), "image/svg+xml"


class ComfyUIProvider(PreviewProvider):
    """Local ComfyUI server (SDXL img2img). Needs a reference image."""

    name = "comfyui"

    def __init__(self, settings: Settings):
        self.s = settings

    def _workflow(self, uploaded: str, prompt: str) -> dict:
        s = self.s
        return {
            "checkpoint": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": s.comfyui_checkpoint}},
            "reference_image": {"class_type": "LoadImage", "inputs": {"image": uploaded}},
            "upscaled_image": {"class_type": "ImageScale", "inputs": {
                "image": ["reference_image", 0], "upscale_method": "lanczos", "width": 1024, "height": 1024,
                "crop": "disabled"}},
            "positive_prompt": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["checkpoint", 1]}},
            "negative_prompt": {"class_type": "CLIPTextEncode",
                                "inputs": {"text": NEGATIVE_PROMPT, "clip": ["checkpoint", 1]}},
            "encoded_latent": {"class_type": "VAEEncode", "inputs": {"pixels": ["upscaled_image", 0],
                                                                      "vae": ["checkpoint", 2]}},
            "sampler": {"class_type": "KSampler", "inputs": {
                "model": ["checkpoint", 0], "positive": ["positive_prompt", 0], "negative": ["negative_prompt", 0],
                "latent_image": ["encoded_latent", 0], "seed": int(uuid.uuid4().int % (2**31)),
                "steps": s.comfyui_steps, "cfg": s.comfyui_cfg_scale, "sampler_name": "dpmpp_2m",
                "scheduler": "karras", "denoise": s.comfyui_denoise_strength}},
            "decoded_image": {"class_type": "VAEDecode", "inputs": {"samples": ["sampler", 0],
                                                                     "vae": ["checkpoint", 2]}},
            "output": {"class_type": "SaveImage", "inputs": {"images": ["decoded_image", 0],
                                                             "filename_prefix": "qirat_preview"}},
        }

    def generate(self, prompt, reference, spec):
        if reference is None:
            raise PreviewProviderError("ComfyUI img2img needs a reference image.")
        base, timeout = self.s.comfyui_base_url.rstrip("/"), self.s.preview_timeout_seconds
        try:
            with httpx.Client(timeout=timeout) as c:
                up = c.post(f"{base}/upload/image", files={"image": ("reference.jpg", reference, "image/jpeg")})
                up.raise_for_status()
                q = c.post(f"{base}/prompt", json={"prompt": self._workflow(up.json()["name"], prompt),
                                                   "client_id": str(uuid.uuid4())})
                q.raise_for_status()
                pid = q.json()["prompt_id"]
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    h = c.get(f"{base}/history/{pid}")
                    entry = h.json().get(pid) if h.status_code == 200 else None
                    if entry:
                        if entry.get("status", {}).get("status_str") == "error":
                            raise PreviewProviderError("ComfyUI job failed")
                        for out in (entry.get("outputs") or {}).values():
                            if out.get("images"):
                                ref = out["images"][0]
                                v = c.get(f"{base}/view", params={"filename": ref["filename"],
                                                                  "subfolder": ref.get("subfolder", ""),
                                                                  "type": ref.get("type", "output")})
                                v.raise_for_status()
                                return v.content, "image/png"
                    time.sleep(self.s.comfyui_poll_interval_seconds)
        except httpx.HTTPError as e:
            raise PreviewProviderError(f"ComfyUI request failed: {e.__class__.__name__}") from e
        raise PreviewProviderError("ComfyUI generation did not complete in time")


class PreviewResult(BaseModel):
    status: str  # ok | timeout | failed | skipped
    provider: str | None = None
    label: str = LABEL_EN
    image_path: str | None = None
    mime: str | None = None
    glb_path: str | None = None
    glb_note: str | None = None
    elapsed_ms: float = 0.0
    error: str | None = None
    prompt: str | None = None


def get_provider(settings: Settings) -> PreviewProvider | None:
    if settings.preview_provider == "offline_demo":
        return OfflineDemoProvider()
    if settings.preview_provider == "comfyui":
        return ComfyUIProvider(settings)
    return None


def render_preview(spec: Spec, *, settings: Settings, media_dir: Path, case_id: str,
                   reference: bytes | None = None, provider: PreviewProvider | None = None,
                   timeout: float | None = None) -> PreviewResult:
    """Never raises and never blocks longer than ``timeout`` seconds."""
    start = time.perf_counter()
    provider = provider or get_provider(settings)
    prompt = build_prompt(spec)
    if provider is None:
        return PreviewResult(status="skipped", prompt=prompt, error="Preview disabled.")
    timeout = settings.preview_timeout_seconds if timeout is None else timeout
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="preview")
    fut = pool.submit(provider.generate, prompt, reference, spec)
    try:
        data, mime = fut.result(timeout=timeout)
    except FutureTimeout:
        # The worker thread cannot be killed; abandon it. The quote carries on without a preview.
        pool.shutdown(wait=False, cancel_futures=True)
        return PreviewResult(status="timeout", provider=provider.name, prompt=prompt,
                             elapsed_ms=round((time.perf_counter() - start) * 1000, 1),
                             error=f"Preview did not finish within {timeout}s.")
    except Exception as e:  # provider errors and anything unexpected: a preview must never break a quote
        pool.shutdown(wait=False)
        return PreviewResult(status="failed", provider=provider.name, prompt=prompt,
                             elapsed_ms=round((time.perf_counter() - start) * 1000, 1),
                             error=f"{e.__class__.__name__}: {e}"[:300])
    pool.shutdown(wait=False)
    ext = {"image/svg+xml": "svg", "image/png": "png", "image/jpeg": "jpg"}.get(mime, "bin")
    out_dir = Path(media_dir) / "previews" / uuid.uuid4().hex  # unguessable: previews derive from customer photos
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"preview.{ext}"
    path.write_bytes(data)
    glb = FIXTURE_GLB if FIXTURE_GLB.exists() else None
    return PreviewResult(
        status="ok", provider=provider.name, image_path=str(path), mime=mime, prompt=prompt,
        glb_path=str(glb) if glb else None,
        glb_note="Demo 3D model, not generated from this design; not manufacturing CAD." if glb else None,
        elapsed_ms=round((time.perf_counter() - start) * 1000, 1))
