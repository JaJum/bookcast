from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from app.core import ratelimit


def test_over_limit_raises_429_with_retry_after():
    pipe = MagicMock()
    pipe.execute.return_value = (11, 300)
    with patch.object(ratelimit.redis_conn, 'pipeline', return_value=pipe):
        with pytest.raises(HTTPException) as exc:
            ratelimit.check_rate('auth:login:1.2.3.4:bob', 10, 600)
    assert exc.value.status_code == 429
    assert exc.value.headers['Retry-After'] == '300'


def test_under_limit_passes_and_redis_down_fails_open():
    pipe = MagicMock(); pipe.execute.return_value = (3, 300)
    with patch.object(ratelimit.redis_conn, 'pipeline', return_value=pipe):
        ratelimit.check_rate('k', 10, 600)
    with patch.object(ratelimit.redis_conn, 'pipeline', side_effect=ConnectionError):
        ratelimit.check_rate('k', 10, 600)  # fail open, logged
