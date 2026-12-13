"""Redis fixed-window rate limiting + per-user daily task quota."""
import logging

from fastapi import HTTPException

from app.core.queue import redis_conn

logger = logging.getLogger(__name__)


def check_rate(key: str, limit: int, window_seconds: int) -> None:
    """Raise 429 + Retry-After when `key` exceeds limit in the window.

    Fails open if Redis is unreachable (queue creation will fail later
    anyway); the attempt is logged for audit.
    """
    try:
        pipe = redis_conn.pipeline()
        pipe.incr(key)
        pipe.ttl(key)
        count, ttl = pipe.execute()
        if ttl < 0:
            redis_conn.expire(key, window_seconds)
            ttl = window_seconds
    except Exception:
        logger.warning('rate limit check unavailable for %s', key, exc_info=True)
        return
    if count > limit:
        logger.warning('rate limited key=%s count=%s limit=%s', key, count, limit)
        raise HTTPException(status_code=429, detail='请求过于频繁，请稍后再试。',
                            headers={'Retry-After': str(max(ttl, 1))})


def client_ip(request) -> str:
    return request.client.host if request and request.client else 'unknown'
