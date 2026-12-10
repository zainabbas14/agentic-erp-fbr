"""Per-client rate limits on the public, unauthenticated endpoints (login, signup, demo).

Fixed windows in Redis: one INCR plus EXPIRE per hit. If Redis is unreachable the limit is
skipped (fail open): a brute-force guard should never take login down with it.
"""

import hashlib
import logging
from collections.abc import Callable

import redis
from fastapi import HTTPException, Request, status

from app.core.config import get_settings

log = logging.getLogger("ratelimit")
_client: redis.Redis | None = None


def _redis() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.Redis.from_url(
            get_settings().redis_url, socket_connect_timeout=0.3, socket_timeout=0.3
        )
    return _client


def client_ip(request: Request) -> str:
    # Behind Caddy, uvicorn's --proxy-headers has already put the real address here.
    return request.client.host if request.client else "unknown"


def hit(key: str, limit: int, window_seconds: int) -> bool:
    """Count one hit. True if still within the limit."""
    if not get_settings().rate_limit_enabled:
        return True
    k = "rl:" + hashlib.sha256(key.encode()).hexdigest()[:32]
    try:
        pipe = _redis().pipeline()
        pipe.incr(k)
        pipe.expire(k, window_seconds, nx=True)
        count = int(pipe.execute()[0])
    except redis.RedisError:
        log.warning("rate limiter unavailable; allowing request")
        return True
    return count <= limit


def reset() -> None:
    """Tests only."""
    try:
        for k in _redis().scan_iter("rl:*"):
            _redis().delete(k)
    except redis.RedisError:
        pass


def limit(name: str, per: Callable[[], int], window_seconds: int) -> Callable[[Request], None]:
    """FastAPI dependency: `Depends(limit("signup", lambda: s.signup_limit_per_hour, 3600))`.
    The limit is read per request so tests and settings changes take effect."""

    def dep(request: Request) -> None:
        if not hit(f"{name}:{client_ip(request)}", per(), window_seconds):
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Too many attempts. Please wait a while and try again.",
                headers={"Retry-After": str(window_seconds)},
            )

    return dep


def redis_ok() -> bool:
    try:
        return bool(_redis().ping())
    except redis.RedisError:
        return False
