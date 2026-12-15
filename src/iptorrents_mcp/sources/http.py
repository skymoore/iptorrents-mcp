"""Small shared HTTP helpers for the concrete torrent sources."""

from __future__ import annotations

import re
from urllib.parse import unquote

import httpx

from iptorrents_mcp.config import Settings
from iptorrents_mcp.errors import (
    AuthError,
    IptorrentsError,
    NotFoundError,
    RateLimitError,
    UpstreamError,
)

HTML_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
RSS_ACCEPT = "application/rss+xml,application/xml;q=0.9,text/xml;q=0.8,*/*;q=0.8"

_LOGIN_PATH_MARKERS = ("/login", "/signin", "/sign-in", "/take_login", "/takelogin")


def build_http_client(
    settings: Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    accept: str = HTML_ACCEPT,
) -> httpx.AsyncClient:
    """Create the async HTTP client used for the lifetime of a source/server.

    Cookies (``uid``, ``pass`` and optional ``cf_clearance``) are attached as a
    client-level cookie jar when configured.
    """
    return httpx.AsyncClient(
        base_url=settings.base_url.rstrip("/") + "/",
        headers={
            "User-Agent": settings.user_agent,
            "Accept": accept,
            "Accept-Language": "en-US,en;q=0.5",
        },
        cookies=settings.cookies(),
        follow_redirects=True,
        timeout=httpx.Timeout(settings.timeout),
        transport=transport,
    )


def check_response(
    response: httpx.Response,
    *,
    what: str = "IPTorrents",
    auth_on_404: bool = False,
) -> None:
    """Map HTTP status codes onto the package's typed errors."""
    status = response.status_code
    if status in (401, 403):
        raise AuthError(
            f"{what} rejected the credentials (HTTP {status}). "
            "Check IPTORRENTS_UID / IPTORRENTS_PASS / IPTORRENTS_CF_CLEARANCE (HTML source) "
            "or IPTORRENTS_PASSKEY (RSS source)."
        )
    if status == 429:
        raise RateLimitError(f"{what} rate limit hit (HTTP 429); retry later.")
    if status == 404:
        if auth_on_404:
            raise AuthError(
                f"{what} returned HTTP 404: the passkey, feed id or URL is probably wrong or expired. "
                "Check IPTORRENTS_PASSKEY / IPTORRENTS_SOURCE."
            )
        raise NotFoundError(f"{what} returned HTTP 404 (not found).")
    if status >= 400:
        raise UpstreamError(f"{what} returned HTTP {status}.")


def check_login_redirect(response: httpx.Response, *, what: str = "IPTorrents") -> None:
    """Raise AuthError when a request ended on a login page."""
    path = (response.url.path or "").lower()
    if any(marker in path for marker in _LOGIN_PATH_MARKERS):
        raise AuthError(
            f"{what} redirected to the login page ({response.url.path}); "
            "the session cookies are missing or expired (set IPTORRENTS_UID and IPTORRENTS_PASS, "
            "plus IPTORRENTS_CF_CLEARANCE if Cloudflare asks for it)."
        )


def looks_like_html(response: httpx.Response) -> bool:
    """True when the response body looks like an HTML page rather than data."""
    content_type = (response.headers.get("content-type") or "").lower()
    if "html" in content_type:
        return True
    head = response.content[:512].lstrip().lower()
    return head.startswith(b"<!doctype html") or head.startswith(b"<html")


def filename_from_content_disposition(header: str | None, fallback: str) -> str:
    """Pick a safe filename from a Content-Disposition header."""
    if header:
        match = re.search(r"filename\*\s*=\s*(?:UTF-8'')?([^;]+)", header, re.I)
        if match is None:
            match = re.search(r'filename\s*=\s*"?([^";]+)"?', header, re.I)
        if match is not None:
            name = unquote(match.group(1).strip().strip('"'))
            name = name.replace("\\", "/").split("/")[-1].strip()
            if name and name not in (".", ".."):
                return name
    return fallback


def wrap_transport_error(exc: Exception, *, what: str = "IPTorrents") -> IptorrentsError:
    """Turn an httpx transport error into an UpstreamError."""
    if isinstance(exc, httpx.TimeoutException):
        return UpstreamError(f"{what} request timed out: {exc}")
    return UpstreamError(f"{what} request failed: {exc}")
