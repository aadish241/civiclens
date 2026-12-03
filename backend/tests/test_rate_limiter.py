"""Unit and FastAPI integration tests for sliding-window API rate limiting."""

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4
import sys

import pytest
from fastapi.testclient import TestClient
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import admin_dashboard as dashboard
import main as main_module
import rate_limiter as rl
from config import get_settings
from main import app
from rate_limiter import SlidingWindowRateLimiter, get_client_ip

client = TestClient(app)


class _FakeClock:
    def __init__(self, initial: float = 100.0):
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


class _FakeQuery:
    def __init__(self, table_name: str, db: "_FakeSupabase"):
        self._table = table_name
        self._db = db
        self._op = "select"
        self._payload = None

    def select(self, *_args, **_kwargs):
        self._op = "select"
        return self

    def insert(self, payload):
        self._op = "insert"
        self._payload = payload
        self._db.inserts.setdefault(self._table, []).append(payload)
        return self

    def update(self, payload):
        self._op = "update"
        self._payload = payload
        return self

    def eq(self, *_args, **_kwargs):
        return self

    def in_(self, *_args, **_kwargs):
        return self

    def gte(self, *_args, **_kwargs):
        return self

    def not_(self):  # pragma: no cover - exposed as property below
        return self

    @property
    def is_(self):
        return self._chain_noop

    def _chain_noop(self, *_args, **_kwargs):
        return self

    def order(self, *_args, **_kwargs):
        return self

    def range(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def execute(self):
        rows = self._db.responses.get((self._table, self._op))
        if rows is None:
            rows = self._db.responses.get(self._table, [])
        if callable(rows):
            rows = rows(self._payload)
        return SimpleNamespace(data=rows)


class _FakeNotFilter:
    def __init__(self, query: _FakeQuery):
        self._query = query

    def is_(self, *_args, **_kwargs):
        return self._query


class _FakeQueryWithNot(_FakeQuery):
    @property
    def not_(self):
        return _FakeNotFilter(self)


class _FakeStorageBucket:
    def upload(self, **_kwargs):
        return {"Key": "mock.png"}

    def get_public_url(self, path: str) -> str:
        return f"https://example.supabase.co/storage/v1/object/public/complaint-photos/{path}"


class _FakeStorage:
    def from_(self, _bucket: str):
        return _FakeStorageBucket()


class _FakeAuth:
    def __init__(self, tokens: dict[str, str]):
        self._tokens = tokens

    def get_user(self, token: str):
        uid = self._tokens.get(token)
        return SimpleNamespace(user=SimpleNamespace(id=uid) if uid else None)


class _FakeSupabase:
    def __init__(self, tokens: dict[str, str] | None = None, responses: dict | None = None):
        self.auth = _FakeAuth(tokens or {})
        self.storage = _FakeStorage()
        self.responses = responses or {}
        self.inserts: dict[str, list] = {}

    def table(self, name: str):
        return _FakeQueryWithNot(name, self)


def _make_image_bytes() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (24, 24), (37, 99, 235)).save(buf, format="PNG")
    return buf.getvalue()


def _patch_settings(monkeypatch, **overrides):
    base = get_settings()
    patched = base.model_copy(update=overrides)
    monkeypatch.setattr(rl, "get_settings", lambda: patched)
    return patched


def _patch_supabase(monkeypatch, fake: _FakeSupabase):
    monkeypatch.setattr(dashboard, "supabase_admin", fake)
    monkeypatch.setattr(main_module, "supabase_admin", fake)


@pytest.fixture(autouse=True)
def reset_rate_limits():
    rl.rate_limiter.reset()
    yield
    rl.rate_limiter.reset()


def test_sliding_window_eviction_and_retry_after():
    clk = _FakeClock(100.0)
    limiter = SlidingWindowRateLimiter(clock=clk)

    r1 = limiter.check("bucket-a", limit=3, window_seconds=10)
    assert (r1.allowed, r1.limit, r1.remaining, r1.reset_after) == (True, 3, 2, 10)

    clk.advance(2.0)  # t = 102.0
    r2 = limiter.check("bucket-a", limit=3, window_seconds=10)
    assert (r2.allowed, r2.remaining) == (True, 1)

    clk.advance(3.0)  # t = 105.0
    r3 = limiter.check("bucket-a", limit=3, window_seconds=10)
    assert (r3.allowed, r3.remaining) == (True, 0)

    r4 = limiter.check("bucket-a", limit=3, window_seconds=10)
    assert (r4.allowed, r4.remaining, r4.reset_after) == (False, 0, 5)

    clk.advance(5.1)  # t = 110.1 -> entry at 100.0 expired, 102.0 & 105.0 active
    r5 = limiter.check("bucket-a", limit=3, window_seconds=10)
    assert (r5.allowed, r5.remaining) == (True, 0)

    limiter.reset()
    r6 = limiter.check("bucket-a", limit=3, window_seconds=10)
    assert (r6.allowed, r6.remaining) == (True, 2)


def test_stale_bucket_pruning():
    clk = _FakeClock(10.0)
    limiter = SlidingWindowRateLimiter(clock=clk)

    assert limiter.check("stale-key", limit=2, window_seconds=5).allowed is True
    assert "stale-key" in limiter._buckets

    clk.advance(61.0)
    assert limiter.check("fresh-key", limit=2, window_seconds=5).allowed is True
    assert "stale-key" not in limiter._buckets
    assert "fresh-key" in limiter._buckets


def test_client_ip_proxy_header_trust(monkeypatch):
    req = SimpleNamespace(
        headers={"x-forwarded-for": "203.0.113.9, 10.0.0.1"},
        client=SimpleNamespace(host="198.51.100.2"),
    )

    _patch_settings(monkeypatch, trust_proxy_headers=False)
    assert get_client_ip(req) == "198.51.100.2"

    _patch_settings(monkeypatch, trust_proxy_headers=True)
    assert get_client_ip(req) == "203.0.113.9"


def test_submit_rate_limit_by_user_device_and_ip(monkeypatch):
    _patch_settings(
        monkeypatch,
        rate_limit_enabled=True,
        rate_limit_submit_user=2,
        rate_limit_submit_ip=5,
        rate_limit_submit_window_seconds=600,
    )
    fake = _FakeSupabase(
        tokens={"tok-u1": "user-1", "tok-u2": "user-2", "tok-u3": "user-3"},
        responses={
            ("users", "select"): [{"is_suspended": False}],
            ("complaints", "insert"): lambda _p: [{"id": str(uuid4())}],
            ("audit_logs", "insert"): [{"id": str(uuid4())}],
        },
    )
    _patch_supabase(monkeypatch, fake)

    img = _make_image_bytes()

    def submit(token: str, device: str):
        return client.post(
            "/api/complaints",
            data={"latitude": "30.356", "longitude": "76.357", "description": "Pothole"},
            files={"photo": ("issue.png", img, "image/png")},
            headers={"Authorization": f"Bearer {token}", "X-Device-Fingerprint": device},
        )

    r1 = submit("tok-u1", "dev-1")
    assert r1.status_code == 201
    assert r1.headers["X-RateLimit-Limit"] == "2"
    assert r1.headers["X-RateLimit-Remaining"] == "1"
    assert fake.inserts["complaints"][-1]["device_fingerprint"] == "dev-1"

    r2 = submit("tok-u1", "dev-1")
    assert r2.status_code == 201
    assert r2.headers["X-RateLimit-Remaining"] == "0"

    # 3rd request from user-1 blocked by per-user limit
    r3 = submit("tok-u1", "dev-other")
    assert r3.status_code == 429
    assert int(r3.headers["Retry-After"]) >= 1
    assert r3.headers["X-RateLimit-Remaining"] == "0"

    # Different user on same device fingerprint blocked by per-device limit
    r4 = submit("tok-u2", "dev-1")
    assert r4.status_code == 429
    assert int(r4.headers["Retry-After"]) >= 1

    # Different user + different device succeeds once more (reaches IP count = 5)
    r5 = submit("tok-u2", "dev-2")
    assert r5.status_code == 201

    # Next fresh user + device hits the IP limit (5 per window)
    r6 = submit("tok-u3", "dev-3")
    assert r6.status_code == 429
    assert int(r6.headers["Retry-After"]) >= 1


def test_ai_classify_rate_limit(monkeypatch):
    _patch_settings(
        monkeypatch,
        rate_limit_enabled=True,
        rate_limit_ai_per_minute=2,
        rate_limit_staff_per_minute=60,
    )
    cid = str(uuid4())
    fake = _FakeSupabase(
        tokens={"tok-admin": "admin-1"},
        responses={
            ("officials", "select"): [{"id": "admin-1", "display_name": "City Admin", "role": "admin"}],
            ("complaints", "select"): [{
                "id": cid,
                "photo_url": "https://example.supabase.co/storage/v1/object/public/complaint-photos/x.jpg",
                "description": "Broken light",
                "latitude": 30.35,
                "longitude": 76.36,
            }],
            ("complaints", "update"): [{"id": cid}],
        },
    )
    _patch_supabase(monkeypatch, fake)
    ai_mock = AsyncMock(return_value={"category": "streetlight"})
    monkeypatch.setattr(main_module, "run_complaint_pipeline", ai_mock)

    headers = {"Authorization": "Bearer tok-admin"}
    r1 = client.post(f"/api/complaints/{cid}/classify", headers=headers)
    r2 = client.post(f"/api/complaints/{cid}/classify", headers=headers)
    r3 = client.post(f"/api/complaints/{cid}/classify", headers=headers)

    assert r1.status_code == 200
    assert r1.headers["X-RateLimit-Remaining"] == "1"
    assert r2.status_code == 200
    assert r2.headers["X-RateLimit-Remaining"] == "0"
    assert r3.status_code == 429
    assert int(r3.headers["Retry-After"]) >= 1
    assert ai_mock.await_count == 2


def test_citizen_confirm_and_dispute_rate_limit(monkeypatch):
    _patch_settings(
        monkeypatch,
        rate_limit_enabled=True,
        rate_limit_citizen_action_per_minute=2,
    )
    cid = str(uuid4())
    fake = _FakeSupabase(
        tokens={"tok-c1": "citizen-1"},
        responses={
            ("complaints", "select"): [{"id": cid, "status": "Resolved"}],
            ("complaints", "update"): [{"id": cid}],
            ("audit_logs", "insert"): [{"id": str(uuid4())}],
        },
    )
    _patch_supabase(monkeypatch, fake)
    headers = {"Authorization": "Bearer tok-c1"}

    r1 = client.post(f"/api/complaints/{cid}/confirm", json={"notes": "Fixed"}, headers=headers)
    r2 = client.post(f"/api/complaints/{cid}/dispute", data={"reason": "Still leaking"}, headers=headers)
    r3 = client.post(f"/api/complaints/{cid}/confirm", json={"notes": "Retry"}, headers=headers)

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429
    assert int(r3.headers["Retry-After"]) >= 1


def test_staff_endpoint_rate_limit(monkeypatch):
    _patch_settings(
        monkeypatch,
        rate_limit_enabled=True,
        rate_limit_staff_per_minute=2,
    )
    fake = _FakeSupabase(
        tokens={"tok-admin": "admin-1"},
        responses={
            ("officials", "select"): [{"id": "admin-1", "display_name": "City Admin", "role": "admin"}],
        },
    )
    _patch_supabase(monkeypatch, fake)
    monkeypatch.setattr(main_module, "check_and_escalate_sla_breaches", AsyncMock(return_value=0))

    headers = {"Authorization": "Bearer tok-admin"}
    assert client.post("/api/sla/check", headers=headers).status_code == 200
    assert client.post("/api/sla/check", headers=headers).status_code == 200

    blocked = client.post("/api/sla/check", headers=headers)
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1


def test_read_rate_limit_groups_route_templates(monkeypatch):
    _patch_settings(
        monkeypatch,
        rate_limit_enabled=True,
        rate_limit_read_per_minute=2,
    )
    fake = _FakeSupabase(
        responses={
            ("complaints", "select"): lambda _p=None: [{
                "id": str(uuid4()),
                "description": "Water leak",
                "category": "water_leak",
                "status": "Submitted",
                "photo_url": "https://example.supabase.co/p.jpg",
                "created_at": "2026-12-03T10:00:00Z",
            }],
            ("audit_logs", "select"): [],
        }
    )
    _patch_supabase(monkeypatch, fake)

    r1 = client.get(f"/api/complaints/{uuid4()}")
    r2 = client.get(f"/api/complaints/{uuid4()}")
    r3 = client.get(f"/api/complaints/{uuid4()}")
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429
    assert int(r3.headers["Retry-After"]) >= 1

    # Different route template uses its own bucket
    r_list = client.get("/api/complaints")
    assert r_list.status_code == 200


def test_rate_limit_disabled_bypasses_all_checks(monkeypatch):
    _patch_settings(
        monkeypatch,
        rate_limit_enabled=False,
        rate_limit_read_per_minute=1,
    )
    fake = _FakeSupabase(responses={("complaints", "select"): []})
    _patch_supabase(monkeypatch, fake)

    for _ in range(4):
        resp = client.get("/api/complaints")
        assert resp.status_code == 200
        assert "X-RateLimit-Limit" not in resp.headers
