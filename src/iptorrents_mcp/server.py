"""FastMCP server wiring: streamable HTTP transport over a TorrentSource."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator, Literal

from fastmcp import FastMCP

from iptorrents_mcp.config import Settings, load_settings
from iptorrents_mcp.sources import TorrentSource, create_source
from iptorrents_mcp.tools import TorrentTools, register_tools

SERVER_INSTRUCTIONS = (
    "IPTorrents torrent search, details and .torrent downloads. "
    "Use search_torrents to find torrents, get_torrent for one torrent's details "
    "and download_torrent to fetch the .torrent file as base64."
)

Transport = Literal["http", "streamable-http", "sse", "stdio"]


def create_server(
    source: TorrentSource | None = None,
    *,
    settings: Settings | None = None,
    max_limit: int = 100,
) -> FastMCP:
    """Build the FastMCP server with the three torrent tools registered.

    ``source`` is injected (dependency injection): when omitted, the backend is
    chosen from ``settings.source`` (rss by default, html when configured).
    """
    settings = settings or load_settings()
    if source is None:
        source = create_source(settings)

    @asynccontextmanager
    async def lifespan(_server: FastMCP) -> AsyncIterator[dict]:
        try:
            yield {}
        finally:
            await source.aclose()

    mcp = FastMCP(name="iptorrents", instructions=SERVER_INSTRUCTIONS, lifespan=lifespan)
    register_tools(mcp, TorrentTools(source, max_limit=max_limit))
    return mcp


def run_server(
    settings: Settings | None = None,
    *,
    host: str | None = None,
    port: int | None = None,
    path: str | None = None,
    transport: Transport = "http",
) -> None:
    """Run the MCP server (streamable HTTP by default) until interrupted."""
    settings = settings or load_settings()
    mcp = create_server(settings=settings)
    if transport == "stdio":
        mcp.run(transport="stdio")
        return
    mcp.run(
        transport=transport,
        host=host or settings.host,
        port=port or settings.port,
        path=path or settings.path,
    )
