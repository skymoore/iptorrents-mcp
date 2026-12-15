"""Tests for the MCP tools with an injected fake TorrentSource."""

import base64

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from iptorrents_mcp.errors import AuthError, NotFoundError, RateLimitError
from iptorrents_mcp.models import DownloadResult, SearchResult, SortField, TorrentDetail
from iptorrents_mcp.server import create_server
from iptorrents_mcp.tools import TorrentTools


async def test_search_torrents_returns_search_result(fake_source):
    tools = TorrentTools(fake_source)
    result = await tools.search_torrents(
        "  ubuntu  ", category="Movies", freeleech_only=True, sort="downloads", limit=10
    )
    assert isinstance(result, SearchResult)
    assert result.count == 2
    assert len(result.results) == 2
    assert result.query.query == "ubuntu"
    assert result.query.category == "Movies"
    assert result.query.freeleech_only is True
    assert result.query.sort is SortField.DOWNLOADS
    assert result.query.limit == 10

    name, args, kwargs = fake_source.calls[0]
    assert name == "search"
    assert args == ("ubuntu",)
    assert kwargs == {
        "category": "Movies",
        "freeleech_only": True,
        "sort": SortField.DOWNLOADS,
        "limit": 10,
    }


async def test_search_torrents_defaults_and_clamping(fake_source):
    tools = TorrentTools(fake_source, max_limit=50)
    result = await tools.search_torrents("ubuntu", limit=500)
    assert result.query.limit == 50
    assert fake_source.calls[-1][2]["limit"] == 50
    assert fake_source.calls[-1][2]["sort"] is SortField.SEEDERS
    assert fake_source.calls[-1][2]["category"] is None

    result_low = await tools.search_torrents("ubuntu", limit=0)
    assert result_low.query.limit == 1
    assert fake_source.calls[-1][2]["limit"] == 1


async def test_search_torrents_completed_alias_and_category_blank(fake_source):
    tools = TorrentTools(fake_source)
    result = await tools.search_torrents("ubuntu", category="   ", sort="completed")
    assert result.query.sort is SortField.DOWNLOADS
    assert result.query.category is None
    assert fake_source.calls[-1][2]["sort"] is SortField.DOWNLOADS


async def test_search_torrents_empty_query_is_tool_error(fake_source):
    tools = TorrentTools(fake_source)
    with pytest.raises(ToolError, match="query"):
        await tools.search_torrents("   ")
    assert fake_source.calls == []


async def test_search_torrents_unknown_sort_is_tool_error(fake_source):
    tools = TorrentTools(fake_source)
    with pytest.raises(ToolError, match="Unknown sort field"):
        await tools.search_torrents("ubuntu", sort="popularity")


async def test_search_torrents_empty_results(fake_source):
    fake_source.search_results = []
    tools = TorrentTools(fake_source)
    result = await tools.search_torrents("nothing matches")
    assert result.count == 0
    assert result.results == []


@pytest.mark.parametrize(
    "error", [AuthError("bad cookies"), NotFoundError("gone"), RateLimitError("slow down")]
)
async def test_search_torrents_maps_typed_errors_to_tool_error(fake_source, error):
    fake_source.error = error
    tools = TorrentTools(fake_source)
    with pytest.raises(ToolError) as excinfo:
        await tools.search_torrents("ubuntu")
    assert type(error).__name__ in str(excinfo.value)
    assert str(error) in str(excinfo.value)


async def test_get_torrent_returns_detail(fake_source):
    tools = TorrentTools(fake_source)
    detail = await tools.get_torrent(42)
    assert isinstance(detail, TorrentDetail)
    assert detail.id == 42
    assert detail.info_hash == "0123456789abcdef0123456789abcdef01234567"
    assert fake_source.calls[-1] == ("get_torrent", (42,), {})


async def test_get_torrent_maps_errors(fake_source):
    fake_source.error = NotFoundError("Torrent 99 not found")
    tools = TorrentTools(fake_source)
    with pytest.raises(ToolError, match="NotFoundError"):
        await tools.get_torrent(99)


async def test_download_torrent_returns_base64_payload(fake_source):
    tools = TorrentTools(fake_source)
    result = await tools.download_torrent(42)
    assert isinstance(result, DownloadResult)
    assert result.torrent_id == 42
    assert result.filename == "ubuntu-24.04.torrent"
    assert result.size_bytes == len(fake_source.download.content)
    assert result.encoding == "base64"
    assert result.content_type == "application/x-bittorrent"
    assert base64.b64decode(result.content_base64) == fake_source.download.content
    assert fake_source.calls[-1] == ("download_torrent", (42,), {})


async def test_download_torrent_maps_errors(fake_source):
    fake_source.error = AuthError("session expired")
    tools = TorrentTools(fake_source)
    with pytest.raises(ToolError, match="AuthError"):
        await tools.download_torrent(42)


async def test_tools_work_through_fastmcp_client(fake_source):
    mcp = create_server(source=fake_source)
    async with Client(mcp) as client:
        tools = await client.list_tools()
        by_name = {tool.name: tool for tool in tools}

        # The original three tools from the brief, plus the RSS source (same interface).
        assert {"search_torrents", "get_torrent", "download_torrent"} <= set(by_name)
        assert set(by_name) == {"search_torrents", "get_torrent", "download_torrent"}

        search_schema = by_name["search_torrents"].input_schema
        assert set(search_schema["properties"]) == {
            "query",
            "category",
            "freeleech_only",
            "sort",
            "limit",
        }
        assert "query" in search_schema["required"]
        for tool in tools:
            assert tool.description and len(tool.description) > 80

        result = await client.call_tool("search_torrents", {"query": "ubuntu", "limit": 1})
        structured = result.structured_content
        assert structured is not None
        assert structured["count"] == 1
        assert structured["results"][0]["id"] == 42
        assert structured["query"]["sort"] == "seeders"

        detail = await client.call_tool("get_torrent", {"torrent_id": 43})
        assert detail.structured_content["id"] == 43

        downloaded = await client.call_tool("download_torrent", {"torrent_id": 43})
        payload = downloaded.structured_content
        assert payload["torrent_id"] == 43
        assert base64.b64decode(payload["content_base64"]) == fake_source.download.content


async def test_tools_report_errors_through_fastmcp_client(fake_source):
    fake_source.error = AuthError("missing IPTORRENTS_PASSKEY")
    mcp = create_server(source=fake_source)
    async with Client(mcp) as client:
        with pytest.raises(ToolError, match="AuthError"):
            await client.call_tool("search_torrents", {"query": "ubuntu"})


async def test_server_closes_injected_source_on_shutdown(fake_source):
    mcp = create_server(source=fake_source)
    async with Client(mcp):
        pass
    assert fake_source.closed is True
