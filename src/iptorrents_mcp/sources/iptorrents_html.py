"""HTML scraper implementation of :class:`TorrentSource` (cookie auth)."""

from __future__ import annotations

import httpx

from iptorrents_mcp.config import Settings
from iptorrents_mcp.errors import AuthError, NotFoundError, ParseError, UpstreamError
from iptorrents_mcp.models import (
    SortField,
    Torrent,
    TorrentDetail,
    TorrentDownload,
    parse_sort,
)

from . import parsing
from .base import TorrentSource
from .http import (
    build_http_client,
    check_login_redirect,
    check_response,
    filename_from_content_disposition,
    looks_like_html,
    wrap_transport_error,
)

#: Maps our sort names onto IPTorrents' ``o`` query parameter.
SORT_TO_PARAM: dict[SortField, str | None] = {
    SortField.RELEVANCE: None,
    SortField.SEEDERS: "seeders",
    SortField.LEECHERS: "leechers",
    SortField.SIZE: "size",
    SortField.DOWNLOADS: "completed",
    SortField.NAME: "name",
    SortField.AGE: "age",
}


def sort_params(sort: SortField | str) -> dict[str, str]:
    """Return the query parameters for a sort field (empty for relevance)."""
    param = SORT_TO_PARAM[parse_sort(sort)]
    return {"o": param} if param else {}


class IPTorrentsHtmlSource(TorrentSource):
    """Scrapes the IPTorrents HTML pages using ``uid``/``pass`` cookies."""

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
            self._settings.require_cookie_credentials()
            self._client = build_http_client(self._settings, transport=self._transport)
        return self._client

    async def _get(self, path: str, params: dict[str, str] | None = None) -> httpx.Response:
        client = await self._get_client()
        try:
            response = await client.get(path, params=params)
        except httpx.HTTPError as exc:
            raise wrap_transport_error(exc) from exc
        check_response(response)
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
        params: dict[str, str] = {"q": query, "qf": ""}
        params.update(sort_params(field))
        category_filter: str | None = None
        if category is not None and str(category).strip():
            category = str(category).strip()
            if category.isdigit():
                params["cat"] = category
            else:
                category_filter = category.lower()

        response = await self._get("/t", params=params)
        check_login_redirect(response)
        torrents = parsing.parse_search_page(response.text, base_url=self._settings.base_url)
        if category_filter is not None:
            torrents = [t for t in torrents if category_filter in t.category.lower()]
        if freeleech_only:
            torrents = [t for t in torrents if t.freeleech]
        return torrents[: max(1, int(limit))]

    async def get_torrent(self, torrent_id: int) -> TorrentDetail:
        if torrent_id <= 0:
            raise NotFoundError(f"Invalid torrent id: {torrent_id}")
        response = await self._get(f"/t/{torrent_id}/")
        check_login_redirect(response)
        return parsing.parse_detail_page(
            response.text, base_url=self._settings.base_url, torrent_id=torrent_id
        )

    async def download_torrent(self, torrent_id: int) -> TorrentDownload:
        if torrent_id <= 0:
            raise NotFoundError(f"Invalid torrent id: {torrent_id}")
        response = await self._get(f"/download.php/{torrent_id}/{torrent_id}.torrent")
        check_login_redirect(response)
        if looks_like_html(response):
            html_text = response.text
            try:
                doc = parsing.load_html(html_text)
            except ParseError:
                doc = None
            if doc is not None and parsing.looks_like_login_page(doc, html_text):
                raise AuthError(
                    "IPTorrents returned a login page instead of the .torrent file; "
                    "the session cookies are missing or expired."
                )
            raise ParseError("Expected a .torrent file but IPTorrents returned an HTML page")
        if not response.content:
            raise UpstreamError("IPTorrents returned an empty .torrent file")
        filename = filename_from_content_disposition(
            response.headers.get("content-disposition"), f"{torrent_id}.torrent"
        )
        return TorrentDownload(torrent_id=torrent_id, filename=filename, content=response.content)

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None
