import asyncio

import pytest

from app.core.ssrf import SSRFBlocked, validate_public_url


@pytest.mark.parametrize('url', [
    'http://127.0.0.1/admin',
    'http://169.254.169.254/latest/meta-data/',
    'http://10.0.0.1/',
    'http://192.168.1.1/',
    'http://[::1]/',
    'file:///etc/passwd',
    'https://example.com:8443/',
    'http://user:pass@example.com/',
])
def test_blocks_private_and_bad_urls(url):
    with pytest.raises(SSRFBlocked):
        asyncio.run(validate_public_url(url))


def test_allows_public_ip():
    asyncio.run(validate_public_url('https://8.8.8.8/'))
