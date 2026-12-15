"""MCP tools over any :class:`TorrentSource`.

The tools are plain async methods on :class:`TorrentTools` (easy to test with a
fake source) and are registered onto a FastMCP server by :func:`register_tools`.
"""

from __future__ import annotations

import base64

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import ValidationError

from iptorrents_mcp.errors import IptorrentsError
from iptorrents_mcp.models import (
    DownloadResult,
    SearchQuery,
    SearchResult,
    TorrentDetail,
)
from iptorrents_mcp.sources.base import TorrentSource


def _tool_error(exc: IptorrentsError) -> ToolError:
    return ToolError(f"{type(exc).__name__}: {exc}")


def _validation_message(exc: ValidationError) -> str:
    parts = []
    for error in exc.errors():
        location = ".".join(str(piece) for piece in error.get("loc", ()))
        message = error.get("msg", "invalid value")
        parts.append(f"{location}: {message}" if location else message)
    return "; ".join(parts) or "invalid parameters"


class TorrentTools:
    """The three MCP tools, bound to one torrent source."""

    def __init__(self, source: TorrentSource, *, max_limit: int = 100) -> None:
        self._source = source
        self._max_limit = max_limit

    @property
    def source(self) -> TorrentSource:
        return self._source

    async def search_torrents(
        self,
        query: str,
        category: str | None = None,
        freeleech_only: bool = False,
        sort: str = "seeders",
        limit: int = 25,
    ) -> SearchResult:
        """Search IPTorrents for torrents matching a text query.

        Use this to find movie, TV, music, game, book or software torrents on
        IPTorrents (a private BitTorrent tracker). Each result includes the
        torrent id, name, category, human-readable size plus size in bytes,
        seeders, leechers, completed downloads, upload timestamp, a freeleech
        flag, the details URL and a direct download URL.

        Args:
            query: Search terms, e.g. "ubuntu 24.04" or "The Office S01".
            category: Optional category filter. A numeric IPTorrents category
                id (e.g. "72") is passed to the site; any other text (e.g.
                "Movies", "TV", "Music/FLAC") filters the returned category
                names case-insensitively.
            freeleech_only: When true, keep only freeleech torrents (downloads
                that do not count against your ratio where the source exposes
                a freeleech marker).
            sort: Result ordering: "seeders" (default), "leechers", "size",
                "downloads" (alias "completed"), "name", "age", or
                "relevance" (site default order; the RSS feed is newest-first
                and is sorted client-side for the other fields). Unknown
                values are rejected.
            limit: Maximum number of results to return (1-100, default 25).

        Returns:
            A SearchResult with the effective query, the list of matching
            Torrent objects, and the count. An empty list is a normal result.
        """
        effective_limit = min(max(int(limit), 1), self._max_limit)
        try:
            parsed = SearchQuery(
                query=query,
                category=category,
                freeleech_only=freeleech_only,
                sort=sort,
                limit=effective_limit,
            )
        except ValidationError as exc:
            raise ToolError(f"Invalid search query: {_validation_message(exc)}") from exc
        try:
            results = await self._source.search(
                parsed.query,
                category=parsed.category,
                freeleech_only=parsed.freeleech_only,
                sort=parsed.sort,
                limit=parsed.limit,
            )
        except IptorrentsError as exc:
            raise _tool_error(exc) from exc
        return SearchResult(query=parsed, results=results, count=len(results))

    async def get_torrent(self, torrent_id: int) -> TorrentDetail:
        """Fetch full details for one IPTorrents torrent by its numeric id.

        Use this after search_torrents (or download_torrent) when you need the
        torrent's detail page: it returns the same fields as a search result
        plus the info hash (when shown) and the description text.

        Args:
            torrent_id: The numeric torrent id (the number after /t/ in an
                IPTorrents details URL).

        Returns:
            A TorrentDetail object.

        Notes:
            With the RSS source the feed itself has no detail lookup, so this
            reads the HTML detail page and needs IPTORRENTS_UID and
            IPTORRENTS_PASS cookies; without them it fails with AuthError.
        """
        try:
            return await self._source.get_torrent(int(torrent_id))
        except IptorrentsError as exc:
            raise _tool_error(exc) from exc

    async def download_torrent(self, torrent_id: int) -> DownloadResult:
        """Download the .torrent file for one IPTorrents torrent.

        The file is returned inline as base64 (MCP responses are JSON), so
        the caller can save it by base64-decoding ``content_base64`` into a
        file named ``filename`` (it is a standard BEP-3 bencoded .torrent
        file ready for any BitTorrent client).

        Args:
            torrent_id: The numeric torrent id from search_torrents.

        Returns:
            A DownloadResult with torrent_id, filename, size_bytes,
            content_type ("application/x-bittorrent"), encoding ("base64")
            and content_base64.
        """
        try:
            download = await self._source.download_torrent(int(torrent_id))
        except IptorrentsError as exc:
            raise _tool_error(exc) from exc
        return DownloadResult(
            torrent_id=download.torrent_id,
            filename=download.filename,
            size_bytes=len(download.content),
            content_base64=base64.b64encode(download.content).decode("ascii"),
        )


def register_tools(mcp: FastMCP, tools: TorrentTools) -> None:
    """Register the three bound methods as FastMCP tools."""
    for method in (tools.search_torrents, tools.get_torrent, tools.download_torrent):
        mcp.tool(name=method.__name__)(method)
