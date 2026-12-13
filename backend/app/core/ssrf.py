"""SSRF guard for fetching untrusted (search-result) URLs."""
import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlsplit

import httpx

MAX_BYTES = 2_000_000
ALLOWED_CONTENT = ('text/html', 'text/plain', 'application/xhtml+xml')


class SSRFBlocked(ValueError):
    pass


def _check_ip(ip: str) -> None:
    addr = ipaddress.ip_address(ip)
    if not addr.is_global:
        raise SSRFBlocked(f'blocked non-public address: {ip}')


async def validate_public_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https'):
        raise SSRFBlocked('only http/https allowed')
    if parts.username or parts.password:
        raise SSRFBlocked('credentials in URL not allowed')
    host = parts.hostname
    if not host:
        raise SSRFBlocked('missing host')
    port = parts.port or (443 if parts.scheme == 'https' else 80)
    if port not in (80, 443):
        raise SSRFBlocked('only ports 80/443 allowed')
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass  # hostname: resolve below
    else:
        _check_ip(host)
        return  # literal public IP
    infos = await asyncio.to_thread(socket.getaddrinfo, host, port, proto=socket.IPPROTO_TCP)
    if not infos:
        raise SSRFBlocked('DNS resolution failed')
    for info in infos:
        _check_ip(info[4][0])


async def safe_get(url: str, *, timeout: float = 15, headers: dict | None = None) -> httpx.Response:
    """GET with per-hop SSRF validation, size and content-type limits."""
    current = url
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        for _ in range(6):
            await validate_public_url(current)
            async with client.stream('GET', current, headers=headers or {}) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get('location')
                    if not location:
                        raise SSRFBlocked('redirect without location')
                    current = urljoin(current, location)
                    continue
                content_type = response.headers.get('content-type', '').split(';')[0].strip()
                if content_type and content_type not in ALLOWED_CONTENT:
                    raise SSRFBlocked(f'blocked content-type: {content_type}')
                body = b''
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise SSRFBlocked('response too large')
                return httpx.Response(response.status_code, content=body,
                                      headers=response.headers, request=response.request)
    raise SSRFBlocked('too many redirects')
