"""render_preview support: provider interface, offline illustration, ComfyUI client, timeout runner.

A preview is an illustration, always labelled as one, and it never blocks a quote: the runner has a
hard timeout and converts every failure into a status instead of an exception.

The ComfyUI client is ported from SpecVision AI's comfyui_provider.py (upload -> queue -> poll -> view).
"""
from __future__ import annotations

import time
import uuid
from abc import ABC, abstractmethod
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from pathlib import Path

import httpx
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel

from app.config import Settings
from app.spec.schema import Spec

LABEL_EN = "Illustration only: front, side and top views; not the final piece"
LABEL_AR = "رسم توضيحي من الأمام والجانب والأعلى فقط، وليس القطعة النهائية"
FIXTURE_GLB = Path(__file__).resolve().parents[2] / "data" / "fixtures" / "offline_demo_ring.glb"
NEGATIVE_PROMPT = "blurry, deformed, extra fingers, text, watermark, low quality, cartoon, distorted metal"
_COLOURS = {"yellow": "#D4AF37", "white": "#E5E4E2", "rose": "#B76E79"}
_STONE_COLOURS = {
    "diamond": "#C8E6F3", "ruby": "#A9162B", "sapphire": "#174A8B",
    "emerald": "#16805A", "amethyst": "#70459A", "pearl": "#F7F1DE",
}


class PreviewProviderError(Exception):
    pass


class PreviewProvider(ABC):
    name = "unknown"

    @abstractmethod
    def generate(self, prompt: str, reference: bytes | None, spec: Spec) -> tuple[bytes, str]:
        """Return (image bytes, mime type) or raise PreviewProviderError."""


def build_prompt(spec: Spec) -> str:
    bits = [spec.colour.value, f"{spec.karat.value}K" if spec.karat.present else None,
            spec.metal.value or "gold", spec.piece_type.value or "jewellery piece"]
    details = []
    for stone in spec.stones.value or []:
        detail = f"{stone.count} {stone.type}"
        if stone.role == "center":
            detail = f"center stone: {detail}"
        else:
            detail = f"side stones: {detail}"
        if stone.carat_each is not None:
            detail += f", {stone.carat_each} carat each"
        details.append(detail)
    if spec.style_notes.present and spec.style_notes.value:
        details.append(f"customer's requested design detail: {str(spec.style_notes.value)[:180]}")
    design = " ".join(str(bit) for bit in bits if bit)
    if details:
        design += "; " + "; ".join(details)
    return (
        f"luxury jewellery concept of {design}; one coherent design shown in a clean three-panel triptych: "
        "front view, side view, and top view; preserve the specified metal, stone types, and stone counts; "
        "soft studio light, neutral background, no text, no watermark"
    )


class OfflineDemoProvider(PreviewProvider):
    """Render a deterministic three-view concept sheet when no image model is configured."""

    name = "offline_demo"

    def generate(self, prompt, reference, spec):
        image = Image.new("RGB", (1200, 480), "#f6f3ee")
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default()
        metal = _COLOURS.get(spec.colour.value or "yellow", _COLOURS["yellow"])
        stones = spec.stones.value or []
        centre = next((stone for stone in stones if stone.role == "center"), None)
        side_count = sum(stone.count for stone in stones if stone.role == "side")
        side = next((stone for stone in stones if stone.role == "side"), None)
        centre_fill = _STONE_COLOURS.get(centre.type if centre else "", "#C8E6F3")
        side_fill = _STONE_COLOURS.get(side.type if side else "", "#C8E6F3")
        is_bangle = spec.piece_type.value == "bangle"

        def band(box, width):
            draw.ellipse(box, outline=metal, width=width)

        def gem(x, y, radius, fill):
            draw.polygon(
                [(x, y - radius), (x + radius, y), (x, y + radius), (x - radius, y)],
                fill=fill, outline=metal,
            )

        def side_gems(center_x, y, radius):
            left_count = (side_count + 1) // 2
            right_count = side_count // 2
            for index in range(min(left_count, 6)):
                x = center_x - 42 - index * 22
                gem(x, y + abs(index - 1) * 4, radius, side_fill)
            for index in range(min(right_count, 6)):
                x = center_x + 42 + index * 22
                gem(x, y + abs(index - 1) * 4, radius, side_fill)

        for index, label in enumerate(("FRONT VIEW", "SIDE VIEW", "TOP VIEW")):
            left = index * 400
            draw.rounded_rectangle((left + 14, 14, left + 386, 466), radius=18, fill="#fffdf9", outline="#e3ddd1", width=2)
            draw.text((left + 28, 30), label, fill="#63564b", font=font)
            centre_x = left + 200
            if is_bangle:
                band((centre_x - 105, 150, centre_x + 105, 360), 24 if index != 1 else 20)
                if index == 1:
                    draw.line((centre_x - 110, 255, centre_x + 110, 255), fill=metal, width=18)
            elif index == 0:
                band((centre_x - 105, 200, centre_x + 105, 405), 24)
                side_gems(centre_x, 190, 9)
                if centre:
                    gem(centre_x, 155, 30, centre_fill)
            elif index == 1:
                draw.arc((centre_x - 110, 225, centre_x + 110, 430), 180, 360, fill=metal, width=24)
                draw.line((centre_x, 242, centre_x, 190), fill=metal, width=11)
                side_gems(centre_x, 215, 8)
                if centre:
                    gem(centre_x, 174, 27, centre_fill)
            else:
                band((centre_x - 125, 185, centre_x + 125, 365), 22)
                side_gems(centre_x, 274, 8)
                if centre:
                    gem(centre_x, 274, 27, centre_fill)
            draw.text((left + 28, 438), LABEL_EN, fill="#63564b", font=font)

        buffer = BytesIO()
        image.save(buffer, format="PNG", optimize=True)
        return buffer.getvalue(), "image/png"


class ComfyUIProvider(PreviewProvider):
    """Local ComfyUI server (SDXL img2img). Needs a reference image."""

    name = "comfyui"

    def __init__(self, settings: Settings):
        self.s = settings

    def _workflow(self, uploaded: str | None, prompt: str) -> dict:
        s = self.s
        workflow = {
            "checkpoint": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": s.comfyui_checkpoint}},
            "positive_prompt": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["checkpoint", 1]}},
            "negative_prompt": {"class_type": "CLIPTextEncode",
                                "inputs": {"text": NEGATIVE_PROMPT, "clip": ["checkpoint", 1]}},
        }
        if uploaded:
            workflow.update({
                "reference_image": {"class_type": "LoadImage", "inputs": {"image": uploaded}},
                "upscaled_image": {"class_type": "ImageScale", "inputs": {
                    "image": ["reference_image", 0], "upscale_method": "lanczos", "width": 1024, "height": 1024,
                    "crop": "disabled"}},
                "encoded_latent": {"class_type": "VAEEncode", "inputs": {"pixels": ["upscaled_image", 0],
                                                                          "vae": ["checkpoint", 2]}},
            })
            latent = ["encoded_latent", 0]
        else:
            workflow["empty_latent"] = {"class_type": "EmptyLatentImage",
                                        "inputs": {"width": 1024, "height": 1024, "batch_size": 1}}
            latent = ["empty_latent", 0]
        workflow.update({
            "sampler": {"class_type": "KSampler", "inputs": {
                "model": ["checkpoint", 0], "positive": ["positive_prompt", 0], "negative": ["negative_prompt", 0],
                "latent_image": latent, "seed": int(uuid.uuid4().int % (2**31)),
                "steps": s.comfyui_steps, "cfg": s.comfyui_cfg_scale, "sampler_name": "dpmpp_2m",
                "scheduler": "karras", "denoise": s.comfyui_denoise_strength}},
            "decoded_image": {"class_type": "VAEDecode", "inputs": {"samples": ["sampler", 0],
                                                                     "vae": ["checkpoint", 2]}},
            "output": {"class_type": "SaveImage", "inputs": {"images": ["decoded_image", 0],
                                                             "filename_prefix": "qirat_preview"}},
        })
        return workflow

    def generate(self, prompt, reference, spec):
        base, timeout = self.s.comfyui_base_url.rstrip("/"), self.s.preview_timeout_seconds
        try:
            with httpx.Client(timeout=timeout) as c:
                uploaded = None
                if reference is not None:
                    up = c.post(f"{base}/upload/image", files={"image": ("reference.jpg", reference, "image/jpeg")})
                    up.raise_for_status()
                    uploaded = up.json()["name"]
                q = c.post(f"{base}/prompt", json={"prompt": self._workflow(uploaded, prompt),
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
