"""Tests for IPTorrentsHtmlSource using httpx.MockTransport (no network)."""

import asyncio

import httpx
import pytest

from iptorrents_mcp.config import Settings
from iptorrents_mcp.errors import (
    AuthError,
    NotFoundError,
    ParseError,
    RateLimitError,
    UpstreamError,
)
from iptorrents_mcp.models import SortField
from iptorrents_mcp.sources import IPTorrentsHtmlSource
from iptorrents_mcp.sources.http import filename_from_content_disposition

HTML_HEADERS = {"content-type": "text/html; charset=utf-8"}


def html_settings(**overrides) -> Settings:
    data = {
        "uid": "U1",
        "pass_cookie": "P1",
        "cf_clearance": "CF1",
        "base_url": "https://iptorrents.test",
        "source": "html",
    }
    data.update(overrides)
    return Settings(_env_file=None, **data)


def run(coro):
    return asyncio.run(coro)


def fixture_transport(
    load_fixture, requests=None, fixture="search_results.html"
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if requests is not None:
            requests.append(request)
        return httpx.Response(
            200, text=load_fixture(fixture), headers=HTML_HEADERS, request=request
        )

    return httpx.MockTransport(handler)


def status_transport(status: int, **kwargs) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, request=request, **kwargs)

    return httpx.MockTransport(handler)


# ---------------------------------------------------------------------------
# search()
# ---------------------------------------------------------------------------


def test_search_sends_cookies_user_agent_and_default_params(load_fixture):
    requests: list[httpx.Request] = []
    source = IPTorrentsHtmlSource(
        html_settings(), transport=fixture_transport(load_fixture, requests)
    )

    async def go():
        results = await source.search("ubuntu")
        await source.aclose()
        return results

    results = run(go())
    assert [t.id for t in results] == [12345, 12346, 12347, 12348]
    request = requests[0]
    assert request.url.path == "/t"
    params = dict(request.url.params)
    assert params["q"] == "ubuntu"
    assert params["qf"] == ""
    assert params["o"] == "seeders"  # default sort
    cookie = request.headers.get("cookie", "")
    assert "uid=U1" in cookie and "pass=P1" in cookie and "cf_clearance=CF1" in cookie
    assert "Firefox" in request.headers.get("user-agent", "")


@pytest.mark.parametrize(
    ("sort", "expected_o"),
    [
        ("relevance", None),
        ("seeders", "seeders"),
        ("leechers", "leechers"),
        ("size", "size"),
        ("downloads", "completed"),
        ("completed", "completed"),
        ("name", "name"),
        ("age", "age"),
    ],
)
def test_search_sort_param(load_fixture, sort, expected_o):
    requests: list[httpx.Request] = []
    source = IPTorrentsHtmlSource(
        html_settings(), transport=fixture_transport(load_fixture, requests)
    )

    async def go():
        return await source.search("ubuntu", sort=sort)

    run(go())
    params = dict(requests[0].url.params)
    assert params.get("o") == expected_o


def test_search_sort_enum_works(load_fixture):
    requests: list[httpx.Request] = []
    source = IPTorrentsHtmlSource(
        html_settings(), transport=fixture_transport(load_fixture, requests)
    )

    async def go():
        return await source.search("ubuntu", sort=SortField.DOWNLOADS)

    run(go())
    assert requests[0].url.params["o"] == "completed"


def test_search_numeric_category_is_sent_as_cat(load_fixture):
    requests: list[httpx.Request] = []
    source = IPTorrentsHtmlSource(
        html_settings(), transport=fixture_transport(load_fixture, requests)
    )

    async def go():
        return await source.search("ubuntu", category="72")

    results = run(go())
    assert requests[0].url.params["cat"] == "72"
    assert len(results) == 4  # server-side filter: results are not filtered again


def test_search_named_category_is_filtered_client_side(load_fixture):
    requests: list[httpx.Request] = []
    source = IPTorrentsHtmlSource(
        html_settings(), transport=fixture_transport(load_fixture, requests)
    )

    async def go():
        return await source.search("ubuntu", category="tv")

    results = run(go())
    assert [t.id for t in results] == [12346]
    assert "cat" not in requests[0].url.params


def test_search_freeleech_only_and_limit(load_fixture):
    source = IPTorrentsHtmlSource(html_settings(), transport=fixture_transport(load_fixture))

    async def go():
        freeleech = await source.search("ubuntu", freeleech_only=True)
        limited = await source.search("ubuntu", limit=2)
        zero = await source.search("ubuntu", limit=0)
        return freeleech, limited, zero

    freeleech, limited, zero = run(go())
    assert [t.id for t in freeleech] == [12346]
    assert [t.id for t in limited] == [12345, 12346]
    assert [t.id for t in zero] == [12345]  # limit is clamped to at least 1


def test_search_without_credentials_raises_auth_error(load_fixture):
    calls: list[httpx.Request] = []
    settings = html_settings(uid=None, pass_cookie=None)
    source = IPTorrentsHtmlSource(settings, transport=fixture_transport(load_fixture, calls))

    async def go():
        await source.search("ubuntu")

    with pytest.raises(AuthError, match="IPTORRENTS_UID"):
        run(go())
    assert calls == []


# ---------------------------------------------------------------------------
# search() error paths
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", [401, 403])
def test_search_auth_rejected(status):
    source = IPTorrentsHtmlSource(html_settings(), transport=status_transport(status))

    async def go():
        await source.search("ubuntu")

    with pytest.raises(AuthError, match=str(status)):
        run(go())


def test_search_rate_limited():
    source = IPTorrentsHtmlSource(html_settings(), transport=status_transport(429))

    async def go():
        await source.search("ubuntu")

    with pytest.raises(RateLimitError):
        run(go())


def test_search_server_error():
    source = IPTorrentsHtmlSource(html_settings(), transport=status_transport(503))

    async def go():
        await source.search("ubuntu")

    with pytest.raises(UpstreamError, match="503"):
        run(go())


def test_search_timeout_is_upstream_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    source = IPTorrentsHtmlSource(html_settings(), transport=httpx.MockTransport(handler))

    async def go():
        await source.search("ubuntu")

    with pytest.raises(UpstreamError, match="timed out"):
        run(go())


def test_search_redirect_to_login_raises_auth_error(load_fixture):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/login"):
            return httpx.Response(
                200, text=load_fixture("login_page.html"), headers=HTML_HEADERS, request=request
            )
        return httpx.Response(302, headers={"location": "/login.php"}, request=request)

    source = IPTorrentsHtmlSource(html_settings(), transport=httpx.MockTransport(handler))

    async def go():
        await source.search("ubuntu")

    with pytest.raises(AuthError, match="login"):
        run(go())


def test_search_200_login_page_raises_auth_error(load_fixture):
    source = IPTorrentsHtmlSource(
        html_settings(), transport=fixture_transport(load_fixture, fixture="login_page.html")
    )

    async def go():
        await source.search("ubuntu")

    with pytest.raises(AuthError, match="Not logged in"):
        run(go())


def test_search_unexpected_page_raises_parse_error(load_fixture):
    source = IPTorrentsHtmlSource(
        html_settings(), transport=fixture_transport(load_fixture, fixture="no_table.html")
    )

    async def go():
        await source.search("ubuntu")

    with pytest.raises(ParseError):
        run(go())


# ---------------------------------------------------------------------------
# get_torrent()
# ---------------------------------------------------------------------------


def test_get_torrent(load_fixture):
    requests: list[httpx.Request] = []
    source = IPTorrentsHtmlSource(
        html_settings(),
        transport=fixture_transport(load_fixture, requests, fixture="torrent_detail.html"),
    )

    async def go():
        return await source.get_torrent(12345)

    detail = run(go())
    assert requests[0].url.path == "/t/12345/"
    assert detail.id == 12345
    assert detail.info_hash == "0123456789abcdef0123456789abcdef01234567"
    assert detail.description and "Ubuntu 24.04 Desktop amd64 ISO" in detail.description


def test_get_torrent_404_is_not_found():
    source = IPTorrentsHtmlSource(html_settings(), transport=status_transport(404))

    async def go():
        await source.get_torrent(99)

    with pytest.raises(NotFoundError, match="404"):
        run(go())


def test_get_torrent_missing_row_is_not_found(load_fixture):
    source = IPTorrentsHtmlSource(
        html_settings(), transport=fixture_transport(load_fixture, fixture="torrent_detail.html")
    )

    async def go():
        await source.get_torrent(99999)

    with pytest.raises(NotFoundError):
        run(go())


def test_get_torrent_invalid_id_makes_no_request():
    requests: list[httpx.Request] = []
    source = IPTorrentsHtmlSource(html_settings(), transport=fixture_transport(None, requests))

    async def go():
        await source.get_torrent(0)

    with pytest.raises(NotFoundError):
        run(go())
    assert requests == []


# ---------------------------------------------------------------------------
# download_torrent()
# ---------------------------------------------------------------------------


def test_download_torrent_success():
    seen: list[httpx.Request] = []
    payload = b"d8:announce13:http://tracker4:infod4:name4:testee"

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            content=payload,
            headers={
                "content-type": "application/x-bittorrent",
                "content-disposition": 'attachment; filename="Ubuntu.24.04.torrent"',
            },
            request=request,
        )

    source = IPTorrentsHtmlSource(html_settings(), transport=httpx.MockTransport(handler))

    async def go():
        return await source.download_torrent(12345)

    download = run(go())
    assert download.torrent_id == 12345
    assert download.filename == "Ubuntu.24.04.torrent"
    assert download.content == payload
    assert seen[0].url.path == "/download.php/12345/12345.torrent"


def test_download_torrent_default_filename():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"torrent-bytes", request=request)

    source = IPTorrentsHtmlSource(html_settings(), transport=httpx.MockTransport(handler))

    async def go():
        return await source.download_torrent(77)

    assert run(go()).filename == "77.torrent"


def test_download_torrent_login_html_is_auth_error(load_fixture):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, text=load_fixture("login_page.html"), headers=HTML_HEADERS, request=request
        )

    source = IPTorrentsHtmlSource(html_settings(), transport=httpx.MockTransport(handler))

    async def go():
        await source.download_torrent(1)

    with pytest.raises(AuthError, match="login"):
        run(go())


def test_download_torrent_other_html_is_parse_error(load_fixture):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, text=load_fixture("no_table.html"), headers=HTML_HEADERS, request=request
        )

    source = IPTorrentsHtmlSource(html_settings(), transport=httpx.MockTransport(handler))

    async def go():
        await source.download_torrent(1)

    with pytest.raises(ParseError, match="HTML"):
        run(go())


def test_download_torrent_404_and_empty_body():
    source404 = IPTorrentsHtmlSource(html_settings(), transport=status_transport(404))

    async def go404():
        await source404.download_torrent(1)

    with pytest.raises(NotFoundError):
        run(go404())

    source_empty = IPTorrentsHtmlSource(
        html_settings(), transport=status_transport(200, content=b"")
    )
    with pytest.raises(UpstreamError, match="empty"):
        run(source_empty.download_torrent(1))


@pytest.mark.parametrize(
    ("header", "fallback", "expected"),
    [
        (None, "1.torrent", "1.torrent"),
        ('attachment; filename="movie.torrent"', "1.torrent", "movie.torrent"),
        ("attachment; filename=movie.torrent", "1.torrent", "movie.torrent"),
        ("attachment; filename*=UTF-8''My%20Movie.torrent", "1.torrent", "My Movie.torrent"),
        ('attachment; filename="../../etc/passwd"', "1.torrent", "passwd"),
        ('attachment; filename="   "', "1.torrent", "1.torrent"),
    ],
)
def test_filename_from_content_disposition(header, fallback, expected):
    assert filename_from_content_disposition(header, fallback) == expected


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------


def test_owned_client_is_closed_and_injected_client_is_not(load_fixture):
    owned = IPTorrentsHtmlSource(html_settings(), transport=fixture_transport(load_fixture))

    async def go_owned():
        await owned.search("ubuntu")
        client = owned._client
        await owned.aclose()
        return client

    assert run(go_owned()).is_closed is True

    injected = httpx.AsyncClient(
        transport=fixture_transport(load_fixture), base_url="https://iptorrents.test/"
    )
    source = IPTorrentsHtmlSource(html_settings(), client=injected)

    async def go_injected():
        await source.search("ubuntu")
        await source.aclose()

    run(go_injected())
    assert injected.is_closed is False
    run(injected.aclose())


def test_context_manager_closes_source(load_fixture):
    source = IPTorrentsHtmlSource(html_settings(), transport=fixture_transport(load_fixture))

    async def go():
        async with source as entered:
            assert entered is source
            await source.search("ubuntu")
        return source._client

    # _client is set to None after aclose()
    assert run(go()) is None
