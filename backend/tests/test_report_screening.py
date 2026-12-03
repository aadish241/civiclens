"""Tests for perceptual photo fingerprinting, screening worker, and abuse cluster review."""

import asyncio
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4
import sys

from fastapi.testclient import TestClient
import httpx
from PIL import Image, ImageDraw
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import admin_dashboard as dashboard
import report_screening as screening
from main import app

client = TestClient(app)
DEMO_DIR = Path(__file__).resolve().parents[2] / "demo" / "thapar"


def hamming(a: str, b: str) -> int:
    return sum(x != y for x, y in zip(a, b))


def textured_photo_bytes(fmt="JPEG", quality=92, size=(160, 120)):
    img = Image.new("RGB", size, (220, 220, 220))
    draw = ImageDraw.Draw(img)
    for i in range(0, 160, 16):
        draw.rectangle([i, (i * 3) % 80, i + 12, ((i * 3) % 80) + 30], fill=((i * 7) % 200, 50, 90))
    draw.ellipse([30, 20, 110, 95], fill=(40, 40, 40), outline=(250, 180, 20), width=4)
    buf = BytesIO()
    img.save(buf, format=fmt, quality=quality)
    return buf.getvalue()


def test_photo_fingerprint_matches_recompressed_and_distinguishes_different_scenes():
    raw_hq = textured_photo_bytes("JPEG", quality=95)
    raw_lq = textured_photo_bytes("JPEG", quality=45)
    h1 = screening.photo_fingerprint(raw_hq)
    h2 = screening.photo_fingerprint(raw_lq)

    assert h1 is not None and len(h1) == 64 and set(h1) <= {"0", "1"}
    assert h2 is not None
    assert hamming(h1, h2) <= 5

    # Untextured / solid and corrupted files return None safely
    flat = BytesIO()
    Image.new("RGB", (100, 100), (128, 128, 128)).save(flat, format="PNG")
    assert screening.photo_fingerprint(flat.getvalue()) is None
    assert screening.photo_fingerprint(b"corrupt-bytes") is None


def test_demo_thapar_photos_fingerprint_cleanly():
    pothole = screening.photo_fingerprint((DEMO_DIR / "pothole.jpg").read_bytes())
    streetlight = screening.photo_fingerprint((DEMO_DIR / "streetlight.jpg").read_bytes())
    garbage_before = screening.photo_fingerprint((DEMO_DIR / "garbage.jpg").read_bytes())
    garbage_after = screening.photo_fingerprint((DEMO_DIR / "garbage-after.jpg").read_bytes())

    assert all(h and len(h) == 64 for h in (pothole, streetlight, garbage_before, garbage_after))
    assert hamming(pothole, streetlight) > 5
    assert hamming(garbage_before, garbage_after) > 5


def test_storage_fingerprint_blocks_external_urls_and_oversized_files(monkeypatch):
    monkeypatch.setattr(
        screening,
        "get_settings",
        lambda: SimpleNamespace(supabase_url="https://proj.supabase.co"),
    )

    class FakeStreamResp:
        def __init__(self, status_code, chunks):
            self.status_code = status_code
            self._chunks = chunks

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def raise_for_status(self):
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("err", request=None, response=None)

        async def aiter_bytes(self):
            for c in self._chunks:
                yield c

    class FakeHttpClient:
        def __init__(self, resp):
            self.resp = resp
            self.called = False

        def stream(self, method, url):
            self.called = True
            return self.resp

    # SSRF / wrong host -> blocked before HTTP call
    ext = FakeHttpClient(FakeStreamResp(200, [textured_photo_bytes()]))
    assert asyncio.run(screening.storage_fingerprint(ext, "https://evil.example.com/storage/v1/object/public/complaint-photos/x.jpg")) is None
    assert not ext.called

    # Wrong bucket path -> blocked
    wrong_bucket = FakeHttpClient(FakeStreamResp(200, [textured_photo_bytes()]))
    assert asyncio.run(screening.storage_fingerprint(wrong_bucket, "https://proj.supabase.co/storage/v1/object/public/other/x.jpg")) is None
    assert not wrong_bucket.called

    # 404 missing file -> returns None
    missing = FakeHttpClient(FakeStreamResp(404, []))
    assert asyncio.run(screening.storage_fingerprint(missing, "https://proj.supabase.co/storage/v1/object/public/complaint-photos/a.jpg")) is None

    # Oversized > MAX_BYTES -> returns None
    oversize = FakeHttpClient(FakeStreamResp(200, [b"a" * (screening.MAX_BYTES + 1)]))
    assert asyncio.run(screening.storage_fingerprint(oversize, "https://proj.supabase.co/storage/v1/object/public/complaint-photos/a.jpg")) is None

    # Valid storage image -> returns 64-bit fingerprint
    valid = FakeHttpClient(FakeStreamResp(200, [textured_photo_bytes()]))
    bits = asyncio.run(screening.storage_fingerprint(valid, "https://proj.supabase.co/storage/v1/object/public/complaint-photos/a.jpg?"))
    assert bits is not None and len(bits) == 64


def test_cluster_review_blocks_merge_on_burst_and_allows_on_duplicate(monkeypatch):
    uid = str(uuid4())
    cid = str(uuid4())
    member_id = str(uuid4())

    fake = MagicMock()
    fake.auth.get_user.return_value.user.id = uid
    officials = MagicMock()
    oq = officials.select.return_value
    oq.eq.return_value = oq
    oq.execute.return_value.data = [{"id": uid, "display_name": "City Admin"}]

    clusters = MagicMock()
    fake.table.side_effect = {"officials": officials, "abuse_clusters": clusters}.__getitem__
    monkeypatch.setattr(dashboard, "supabase_admin", fake)

    # Burst cluster cannot be merged as duplicates -> 422
    clusters.select.return_value.eq.return_value.execute.return_value.data = [
        {"id": cid, "kind": "burst"}
    ]
    burst_resp = client.post(
        f"/api/admin/clusters/{cid}/review",
        json={"action": "merge", "complaint_id": member_id},
        headers={"Authorization": "Bearer sess"},
    )
    assert burst_resp.status_code == 422
    fake.rpc.assert_not_called()

    # Duplicate cluster merge calls admin_review_cluster -> 200
    clusters.select.return_value.eq.return_value.execute.return_value.data = [
        {"id": cid, "kind": "duplicate"}
    ]
    fake.rpc.return_value.execute.return_value.data = None
    dup_resp = client.post(
        f"/api/admin/clusters/{cid}/review",
        json={"action": "merge", "complaint_id": member_id},
        headers={"Authorization": "Bearer sess"},
    )
    assert dup_resp.status_code == 200
    assert dup_resp.json() == {"ok": True}
    fake.rpc.assert_called_once_with(
        "admin_review_cluster",
        {
            "p_cluster": cid,
            "p_actor": uid,
            "p_action": "merge",
            "p_complaint": member_id,
        },
    )
