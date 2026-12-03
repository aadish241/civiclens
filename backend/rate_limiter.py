"""
CivicLens Backend — In-Memory Sliding-Window API Rate Limiter (FR-T3 / NFR-7)
=============================================================================
Protects complaint intake, Gemini AI triggers, citizen verification actions,
staff workflows, and read routes from burst abuse and excessive LLM API cost.

Supports multi-dimensional keys:
  - Client IP (`request.client.host`, optionally `X-Forwarded-For` when
    `trust_proxy_headers=True`)
  - Authenticated user ID (`auth.users.id`)
  - Device fingerprint (`X-Device-Fingerprint` header or form field)
"""

from collections import deque
from dataclasses import dataclass
import math
import threading
import time
from typing import Callable, Optional

from fastapi import Depends, HTTPException, Request, Response

from config import get_settings


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    reset_after: int


class SlidingWindowRateLimiter:
    """Thread-safe sliding-window rate limiter with bounded memory pruning."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}
        self._bucket_windows: dict[str, int] = {}
        self._last_prune = self._clock()

    def check(self, key: str, limit: int, window_seconds: int) -> RateLimitResult:
        now = self._clock()
        cutoff = now - window_seconds

        with self._lock:
            self._maybe_prune(now)
            entries = self._buckets.setdefault(key, deque())
            self._bucket_windows[key] = window_seconds

            while entries and entries[0] <= cutoff:
                entries.popleft()

            if len(entries) >= limit:
                oldest = entries[0]
                retry_after = max(1, math.ceil(oldest + window_seconds - now))
                return RateLimitResult(
                    allowed=False,
                    limit=limit,
                    remaining=0,
                    reset_after=retry_after,
                )

            entries.append(now)
            remaining = max(0, limit - len(entries))
            oldest = entries[0] if entries else now
            reset_after = max(1, math.ceil(oldest + window_seconds - now))
            return RateLimitResult(
                allowed=True,
                limit=limit,
                remaining=remaining,
                reset_after=reset_after,
            )

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()
            self._bucket_windows.clear()
            self._last_prune = self._clock()

    def _maybe_prune(self, now: float) -> None:
        if now - self._last_prune < 60:
            return
        self._last_prune = now
        stale_keys = []
        for k, entries in self._buckets.items():
            window = self._bucket_windows.get(k, 60)
            cutoff = now - window
            while entries and entries[0] <= cutoff:
                entries.popleft()
            if not entries:
                stale_keys.append(k)
        for k in stale_keys:
            self._buckets.pop(k, None)
            self._bucket_windows.pop(k, None)


rate_limiter = SlidingWindowRateLimiter()


def get_client_ip(request: Request) -> str:
    settings = get_settings()
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            first = forwarded.split(",")[0].strip()
            if first:
                return first
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def get_device_fingerprint(request: Request) -> Optional[str]:
    raw = request.headers.get("x-device-fingerprint", "").strip()
    if not raw:
        return None
    return raw[:128]


def _enforce(
    response: Response,
    checks: list[tuple[str, int, int]],
) -> None:
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return

    tightest: Optional[RateLimitResult] = None
    for key, limit, window_seconds in checks:
        if limit <= 0 or window_seconds <= 0:
            continue
        res = rate_limiter.check(key, limit=limit, window_seconds=window_seconds)
        if not res.allowed:
            raise HTTPException(
                status_code=429,
                detail=f"Too many requests. Please try again in {res.reset_after} seconds.",
                headers={
                    "Retry-After": str(res.reset_after),
                    "X-RateLimit-Limit": str(res.limit),
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": str(res.reset_after),
                },
            )
        if tightest is None or res.remaining < tightest.remaining:
            tightest = res

    if tightest is not None:
        response.headers["X-RateLimit-Limit"] = str(tightest.limit)
        response.headers["X-RateLimit-Remaining"] = str(tightest.remaining)
        response.headers["X-RateLimit-Reset"] = str(tightest.reset_after)


def _route_key(request: Request) -> str:
    route = request.scope.get("route")
    return getattr(route, "path", request.url.path)


def limit_read(request: Request, response: Response) -> None:
    s = get_settings()
    ip = get_client_ip(request)
    _enforce(response, [(f"read:ip:{ip}:{_route_key(request)}", s.rate_limit_read_per_minute, 60)])


def limit_submit_ip(request: Request, response: Response) -> None:
    s = get_settings()
    ip = get_client_ip(request)
    _enforce(
        response,
        [(f"submit:ip:{ip}", s.rate_limit_submit_ip, s.rate_limit_submit_window_seconds)],
    )


def enforce_submit_actor_limit(
    request: Request,
    response: Response,
    user_id: str,
    device_fingerprint: Optional[str] = None,
) -> None:
    s = get_settings()
    checks = [
        (f"submit:user:{user_id}", s.rate_limit_submit_user, s.rate_limit_submit_window_seconds)
    ]
    fp = (device_fingerprint or "").strip()[:128] or get_device_fingerprint(request)
    if fp:
        checks.append(
            (f"submit:device:{fp}", s.rate_limit_submit_user, s.rate_limit_submit_window_seconds)
        )
    _enforce(response, checks)


def limit_citizen_ip(request: Request, response: Response) -> None:
    s = get_settings()
    ip = get_client_ip(request)
    _enforce(response, [(f"citizen:ip:{ip}", s.rate_limit_citizen_action_per_minute, 60)])


def enforce_citizen_actor_limit(
    response: Response,
    user_id: str,
) -> None:
    s = get_settings()
    _enforce(response, [(f"citizen:user:{user_id}", s.rate_limit_citizen_action_per_minute, 60)])


def limit_ai_trigger(
    request: Request,
    response: Response,
    actor_id: Optional[str] = None,
) -> None:
    s = get_settings()
    ip = get_client_ip(request)
    checks = [(f"ai:ip:{ip}", s.rate_limit_ai_per_minute, 60)]
    if actor_id:
        checks.append((f"ai:actor:{actor_id}", s.rate_limit_ai_per_minute, 60))
    _enforce(response, checks)


def limit_staff_ip(request: Request, response: Response) -> None:
    s = get_settings()
    ip = get_client_ip(request)
    _enforce(response, [(f"staff:ip:{ip}", s.rate_limit_staff_per_minute, 60)])


def enforce_staff_actor_limit(
    response: Response,
    actor_id: str,
) -> None:
    s = get_settings()
    _enforce(response, [(f"staff:actor:{actor_id}", s.rate_limit_staff_per_minute, 60)])
