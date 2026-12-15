"""The data-source interface the rest of the application depends on."""

from __future__ import annotations

from abc import ABC, abstractmethod

from iptorrents_mcp.models import SortField, Torrent, TorrentDetail, TorrentDownload, parse_sort


class TorrentSource(ABC):
    """Abstract torrent backend (HTML scraper, RSS feed, fake test double, ...).

    Implementations must be async (no blocking I/O inside coroutines) and must
    raise the typed errors from :mod:`iptorrents_mcp.errors`.
    """

    @abstractmethod
    async def search(
        self,
        query: str,
        *,
        category: str | None = None,
        freeleech_only: bool = False,
        sort: SortField | str = SortField.SEEDERS,
        limit: int = 25,
    ) -> list[Torrent]:
        """Search for torrents matching ``query``.

        ``category`` is either a numeric category id (passed to the site) or a
        category name filtered client-side. ``limit`` is the maximum number of
        results returned (at least 1).
        """

    @abstractmethod
    async def get_torrent(self, torrent_id: int) -> TorrentDetail:
        """Return details for one torrent or raise :class:`NotFoundError`."""

    @abstractmethod
    async def download_torrent(self, torrent_id: int) -> TorrentDownload:
        """Download the ``.torrent`` file and return its bytes and filename."""

    async def aclose(self) -> None:
        """Release network resources (default: nothing to release)."""

    async def __aenter__(self) -> "TorrentSource":
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        await self.aclose()


def sort_torrents(torrents: list[Torrent], sort: SortField | str) -> list[Torrent]:
    """Return ``torrents`` sorted client-side for backends without server-side sort.

    ``seeders``/``leechers``/``downloads``/``size``/``age`` sort descending;
    ``name`` sorts case-insensitively ascending; ``relevance`` keeps input order.
    """
    field = parse_sort(sort)
    if field is SortField.RELEVANCE:
        return list(torrents)
    if field is SortField.NAME:
        return sorted(torrents, key=lambda t: t.name.casefold())
    if field is SortField.SIZE:
        return sorted(torrents, key=lambda t: t.size_bytes or 0, reverse=True)
    if field is SortField.AGE:
        return sorted(torrents, key=lambda t: (t.added is not None, t.added), reverse=True)
    key = {
        SortField.SEEDERS: lambda t: t.seeders,
        SortField.LEECHERS: lambda t: t.leechers,
        SortField.DOWNLOADS: lambda t: t.downloads,
    }[field]
    return sorted(torrents, key=key, reverse=True)
