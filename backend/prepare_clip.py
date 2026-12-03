"""Prepare the pinned CLIP image encoder. Run during a build or before local startup."""

import hashlib
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

ASSETS = Path(__file__).resolve().parent / "clip_assets"
MODEL_FILE = ASSETS / "vision_model_quantized.onnx"
REVISION = "6ef1ebc8b0766a7a8d11b146462c99cdf74dd22d"
MODEL_URL = f"https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/{REVISION}/onnx/{MODEL_FILE.name}"
MODEL_SHA256 = "583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299"


def prepare_model():
    ASSETS.mkdir(exist_ok=True)
    if MODEL_FILE.is_file():
        with MODEL_FILE.open("rb") as existing:
            if hashlib.file_digest(existing, "sha256").hexdigest() == MODEL_SHA256:
                return MODEL_FILE

    with NamedTemporaryFile(dir=ASSETS, delete=False) as destination:
        partial = Path(destination.name)
    try:
        digest = hashlib.sha256()
        with urlopen(MODEL_URL, timeout=60) as source, partial.open("wb") as destination:
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
                destination.write(chunk)
        if digest.hexdigest() != MODEL_SHA256:
            raise ValueError("Downloaded CLIP encoder failed its checksum.")
        partial.replace(MODEL_FILE)
    finally:
        partial.unlink(missing_ok=True)
    return MODEL_FILE


if __name__ == "__main__":
    print(f"CLIP encoder ready: {prepare_model().name}")
