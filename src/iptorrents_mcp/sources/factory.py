"""Pick the configured torrent source backend."""

from __future__ import annotations

import httpx

from iptorrents_mcp.config import Settings

from .base import TorrentSource
from .iptorrents_html import IPTorrentsHtmlSource
from .iptorrents_rss import IptorrentsRssSource


def create_source(
    settings: Settings,
    *,
    client: httpx.AsyncClient | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> TorrentSource:
    """Instantiate the backend selected by ``settings.source`` (``rss`` or ``html``)."""
    if settings.source == "rss":
        return IptorrentsRssSource(settings, client=client, transport=transport)
    if settings.source == "html":
        return IPTorrentsHtmlSource(settings, client=client, transport=transport)
    raise ValueError(f"Unknown IPTORRENTS_SOURCE: {settings.source!r}")
