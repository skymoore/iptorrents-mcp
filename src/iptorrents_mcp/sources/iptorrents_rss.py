"""RSS/XML feed implementation of :class:`TorrentSource` (passkey auth).

The feed endpoint ``/t.rss?u=<uid>;tp=<passkey>;<category ids>;q=<query>``
works without cookies: the ``tp`` passkey is the credential and a wrong
passkey answers HTTP 404. Up to 100 items come back newest-first with the
size, category and seeder/leecher counts embedded in ``<description>`` and the
per-torrent download URL in ``<enclosure>``.
"""

from __future__ import annotations

import re
from urllib.parse import quote

import httpx

from iptorrents_mcp.config import Settings
from iptorrents_mcp.errors import AuthError, NotFoundError, ParseError
from iptorrents_mcp.models import (
    SortField,
    Torrent,
    TorrentDetail,
    TorrentDownload,
    parse_sort,
)

from . import parsing
from .base import TorrentSource, sort_torrents
from .http import (
    RSS_ACCEPT,
    build_http_client,
    check_login_redirect,
    check_response,
    filename_from_content_disposition,
    looks_like_html,
    wrap_transport_error,
)


def _split_category(category: str | None) -> tuple[list[str], str | None]:
    """Split a category argument into numeric ids and/or a name filter."""
    if category is None or not str(category).strip():
        return [], None
    raw = str(category).strip()
    parts = [part for part in re.split(r"[,\s]+", raw) if part]
    if parts and all(part.isdigit() for part in parts):
        return parts, None
    return [], raw.lower()


def build_feed_url(settings: Settings, *, query: str, category_ids: list[str] | None = None) -> str:
    """Build the ``t.rss`` URL for a query and optional numeric category ids.

    Layout observed from the site's own RSS generator:
    ``/t.rss?u=<uid>;tp=<passkey>;<cat>;<cat>;q=<query>``. The ``u`` segment
    is omitted when no uid is configured and ``q`` is omitted for an empty
    query.
    """
    passkey = settings.require_passkey()
    parts: list[str] = []
    if settings.uid:
        parts.append(f"u={settings.uid}")
    parts.append(f"tp={passkey}")
    for category_id in category_ids or []:
        cid = str(category_id).strip()
        if not cid.isdigit():
            raise ValueError(f"RSS feed category ids must be numeric, got {category_id!r}")
        parts.append(cid)
    if query:
        parts.append(f"q={quote(query, safe='')}")
    return f"{settings.base_url.rstrip('/')}/t.rss?" + ";".join(parts)


class IptorrentsRssSource(TorrentSource):
    """Searches the IPTorrents RSS feed using a passkey (no cookies needed)."""

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._client = client
        self._transport = transport
        self._owns_client = client is None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = build_http_client(
                self._settings, transport=self._transport, accept=RSS_ACCEPT
            )
        return self._client

    async def _get(
        self, url: str, *, what: str = "IPTorrents RSS feed", auth_on_404: bool = True
    ) -> httpx.Response:
        client = await self._get_client()
        try:
            response = await client.get(url)
        except httpx.HTTPError as exc:
            raise wrap_transport_error(exc, what="IPTorrents") from exc
        check_response(response, what=what, auth_on_404=auth_on_404)
        return response

    async def search(
        self,
        query: str,
        *,
        category: str | None = None,
        freeleech_only: bool = False,
        sort: SortField | str = SortField.SEEDERS,
        limit: int = 25,
    ) -> list[Torrent]:
        field = parse_sort(sort)
        category_ids, category_filter = _split_category(category)
        url = build_feed_url(self._settings, query=query, category_ids=category_ids)
        response = await self._get(url)
        if looks_like_html(response):
            raise AuthError(
                "IPTorrents returned an HTML page instead of the RSS feed; "
                "the passkey may be invalid or the request was blocked. Check IPTORRENTS_PASSKEY."
            )
        torrents = parsing.parse_rss_feed(response.text, base_url=self._settings.base_url)
        if category_filter is not None:
            torrents = [t for t in torrents if category_filter in t.category.lower()]
        if freeleech_only:
            torrents = [t for t in torrents if t.freeleech]
        # The feed has no sort parameter, so ordering is done client-side.
        torrents = sort_torrents(torrents, field)
        return torrents[: max(1, int(limit))]

    async def get_torrent(self, torrent_id: int) -> TorrentDetail:
        """Fetch the HTML detail page; the RSS feed itself has no per-torrent lookup.

        Needs the HTML session cookies (``IPTORRENTS_UID`` and
        ``IPTORRENTS_PASS``); raises :class:`AuthError` when they are missing.
        """
        if torrent_id <= 0:
            raise NotFoundError(f"Invalid torrent id: {torrent_id}")
        self._settings.require_cookie_credentials()
        response = await self._get(
            f"/t/{torrent_id}/", what="IPTorrents detail page", auth_on_404=False
        )
        check_login_redirect(response)
        return parsing.parse_detail_page(
            response.text, base_url=self._settings.base_url, torrent_id=torrent_id
        )

    async def download_torrent(self, torrent_id: int) -> TorrentDownload:
        if torrent_id <= 0:
            raise NotFoundError(f"Invalid torrent id: {torrent_id}")
        passkey = self._settings.require_passkey()
        url = (
            f"{self._settings.base_url.rstrip('/')}/download.php/{torrent_id}/"
            f"{torrent_id}.torrent?torrent_pass={quote(passkey, safe='')}"
        )
        response = await self._get(url, what="IPTorrents download", auth_on_404=False)
        if looks_like_html(response):
            html_text = response.text
            try:
                doc = parsing.load_html(html_text)
            except ParseError:
                doc = None
            if doc is not None and parsing.looks_like_login_page(doc, html_text):
                raise AuthError(
                    "IPTorrents returned a login page instead of the .torrent file; "
                    "check IPTORRENTS_PASSKEY (torrent_pass)."
                )
            raise ParseError(
                "Expected a .torrent file but IPTorrents returned an HTML page "
                "(the passkey may be invalid or the torrent unavailable)."
            )
        if not response.content:
            raise ParseError("IPTorrents returned an empty .torrent file")
        filename = filename_from_content_disposition(
            response.headers.get("content-disposition"), f"{torrent_id}.torrent"
        )
        return TorrentDownload(torrent_id=torrent_id, filename=filename, content=response.content)

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None
