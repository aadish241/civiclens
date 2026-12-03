"""Classify uploaded civic photos with the local quantized CLIP ViT-B/32 encoder."""

import asyncio
from functools import lru_cache
from io import BytesIO
from urllib.parse import urlsplit

import httpx
import numpy as np
import onnxruntime as ort
from PIL import Image, ImageOps

from config import get_settings
from prepare_clip import ASSETS, prepare_model

MODEL_NAME = "CLIP ViT-B/32"
OUTAGE_NOTE = "Automatic classification is temporarily unavailable. Your report is saved for review."
GEMINI_OUTAGE_NOTE = "Gemini was unavailable. Your report is saved for review."
LEGACY_GEMINI_FAILURE = "Analysis encountered error: All Gemini models failed."
MAX_BYTES = 12 * 1024 * 1024
LABELS = {
    "pothole": "road surface damage", "garbage": "uncollected waste",
    "streetlight": "a streetlight issue", "water_leak": "a water or drainage leak",
    "other": "another public infrastructure issue", "unrelated": "an unrelated scene",
}
SEVERITIES = ("low", "medium", "high")
inference_slot = asyncio.Semaphore(1)


class ClassifierUnavailable(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _load_model():
    try:
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        options.add_session_config_entry("session.disable_prepacking", "1")
        with np.load(ASSETS / "labels.npz", allow_pickle=False) as labels:
            vectors = {name: labels[name] for name in labels.files}
        session = ort.InferenceSession(str(prepare_model()), options, providers=["CPUExecutionProvider"])
        return session, vectors
    except Exception as exc:
        raise ClassifierUnavailable("The CLIP image encoder could not be loaded.") from exc


def _pixels(raw):
    with Image.open(BytesIO(raw)) as original:
        if original.width * original.height > 64_000_000:
            raise ValueError("Photo exceeds the supported resolution.")
        # Decode large phone JPEGs at reduced resolution before allocating RGB buffers.
        original.draft("RGB", (448, 448))
        if original.width * original.height > 24_000_000:
            raise ValueError("Photo exceeds the supported resolution.")
        oriented = ImageOps.exif_transpose(original)
        image = ImageOps.fit(oriented.convert("RGB"), (224, 224), method=Image.Resampling.BICUBIC)
    pixels = np.asarray(image, dtype=np.float32) / 255
    pixels -= np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
    pixels /= np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
    return np.ascontiguousarray(pixels.transpose(2, 0, 1)[None])


def _classify(raw):
    pixels = _pixels(raw)
    session, vectors = _load_model()
    embedding = session.run(["image_embeds"], {"pixel_values": pixels})[0][0]
    embedding /= np.linalg.norm(embedding)
    # CLIP uses a learned logit scale near 100. Compare the best visual prompt per group.
    logits = np.array([(vectors[name] @ embedding).max() for name in LABELS]) * 100
    weights = np.exp(logits - logits.max())
    best = int(logits.argmax())
    label = tuple(LABELS)[best]
    civic = label != "unrelated"
    severity = None
    if civic:
        severity = SEVERITIES[int((vectors[f"severity_{label}"] @ embedding).argmax())]
        description = f"AI Classifier matched this photo to {LABELS[label]}. Estimated priority: {severity}."
    else:
        description = "AI Classifier found no clear civic issue in this photo. A ward officer will review it."
    return {
        "model": MODEL_NAME, "category": label if civic else "other", "severity": severity,
        "confidence_score": float(weights[best] / weights.sum()),
        "ai_description": description, "is_civic_issue": civic,
    }


async def analyze_image_bytes(img_bytes: bytes, content_type: str, user_description: str | None = None):
    if len(img_bytes) > MAX_BYTES:
        raise ValueError("Photo exceeds the supported file size.")
    async with inference_slot:
        return await asyncio.to_thread(_classify, img_bytes)


async def analyze_complaint_image(photo_url: str, user_description: str | None = None):
    source, project = urlsplit(photo_url), urlsplit(get_settings().supabase_url)
    if (source.scheme, source.netloc) != (project.scheme, project.netloc) or not source.path.startswith(
        "/storage/v1/object/public/complaint-photos/"
    ):
        raise ValueError("The complaint photo is outside the project's storage bucket.")
    async with inference_slot:
        raw = bytearray()
        async with httpx.AsyncClient(timeout=20) as client, client.stream("GET", photo_url) as response:
            response.raise_for_status()
            async for chunk in response.aiter_bytes():
                if len(raw) + len(chunk) > MAX_BYTES:
                    raise ValueError("Photo exceeds the supported file size.")
                raw.extend(chunk)
        return await asyncio.to_thread(_classify, raw)
