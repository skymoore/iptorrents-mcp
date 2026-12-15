"""Tests for IptorrentsRssSource using httpx.MockTransport (no network)."""

from datetime import datetime, timezone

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
from iptorrents_mcp.sources import IPTorrentsHtmlSource, IptorrentsRssSource, create_source
from iptorrents_mcp.sources.iptorrents_rss import build_feed_url

RSS_HEADERS = {"content-type": "application/rss+xml; charset=utf-8"}


def rss_settings(**overrides) -> Settings:
    data = {"uid": "2198649", "passkey": "tpsecret123", "base_url": "https://iptorrents.test"}
    data.update(overrides)
    return Settings(_env_file=None, **data)


def feed_transport(load_fixture, requests=None, **response_kwargs) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if requests is not None:
            requests.append(request)
        body = response_kwargs.pop("text", None)
        if body is None:
            body = load_fixture("feed.xml")
        return httpx.Response(200, text=body, headers=RSS_HEADERS, request=request)

    return httpx.MockTransport(handler)


def status_transport(status: int, **kwargs) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, request=request, **kwargs)

    return httpx.MockTransport(handler)


def run(coro):
    import asyncio

    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# Feed URL construction
# ---------------------------------------------------------------------------


def test_build_feed_url_with_uid_query_and_category():
    settings = rss_settings()
    assert build_feed_url(settings, query="ubuntu") == (
        "https://iptorrents.test/t.rss?u=2198649;tp=tpsecret123;q=ubuntu"
    )
    assert build_feed_url(settings, query="ubuntu", category_ids=["48"]) == (
        "https://iptorrents.test/t.rss?u=2198649;tp=tpsecret123;48;q=ubuntu"
    )
    assert build_feed_url(settings, query="ubuntu", category_ids=["48", "101"]) == (
        "https://iptorrents.test/t.rss?u=2198649;tp=tpsecret123;48;101;q=ubuntu"
    )
    assert build_feed_url(settings, query="the office & more") == (
        "https://iptorrents.test/t.rss?u=2198649;tp=tpsecret123;q=the%20office%20%26%20more"
    )
    assert (
        build_feed_url(settings, query="")
        == "https://iptorrents.test/t.rss?u=2198649;tp=tpsecret123"
    )


def test_build_feed_url_without_uid():
    settings = rss_settings(uid=None)
    assert build_feed_url(settings, query="ubuntu") == (
        "https://iptorrents.test/t.rss?tp=tpsecret123;q=ubuntu"
    )


def test_build_feed_url_rejects_non_numeric_category_and_missing_passkey():
    with pytest.raises(ValueError):
        build_feed_url(rss_settings(), query="x", category_ids=["movies"])
    with pytest.raises(AuthError, match="IPTORRENTS_PASSKEY"):
        build_feed_url(rss_settings(passkey=None), query="x")


# ---------------------------------------------------------------------------
# search()
# ---------------------------------------------------------------------------


def test_search_requests_feed_and_sorts_by_seeders_by_default(load_fixture):
    requests: list[httpx.Request] = []
    source = IptorrentsRssSource(rss_settings(), transport=feed_transport(load_fixture, requests))

    async def go():
        results = await source.search("ubuntu")
        await source.aclose()
        return results

    results = run(go())
    assert len(requests) == 1
    assert requests[0].method == "GET"
    assert str(requests[0].url) == (
        "https://iptorrents.test/t.rss?u=2198649;tp=tpsecret123;q=ubuntu"
    )
    assert [t.id for t in results] == [2198651, 2198650, 2198649, 2198652]
    assert [t.seeders for t in results] == [1024, 120, 73, 10]


@pytest.mark.parametrize(
    ("sort", "expected_ids"),
    [
        ("age", [2198652, 2198651, 2198650, 2198649]),
        ("size", [2198649, 2198650, 2198651, 2198652]),
        ("name", [2198649, 2198651, 2198652, 2198650]),
        ("leechers", [2198651, 2198650, 2198652, 2198649]),
        ("relevance", [2198649, 2198650, 2198651, 2198652]),
        (
            "downloads",
            [2198649, 2198650, 2198651, 2198652],
        ),  # RSS has no downloads -> stable input order
    ],
)
def test_search_client_side_sorting(load_fixture, sort, expected_ids):
    source = IptorrentsRssSource(rss_settings(), transport=feed_transport(load_fixture))

    async def go():
        return await source.search("ubuntu", sort=sort)

    assert [t.id for t in run(go())] == expected_ids


def test_search_limit_and_freeleech_filter(load_fixture):
    source = IptorrentsRssSource(rss_settings(), transport=feed_transport(load_fixture))

    async def go():
        limited = await source.search("ubuntu", limit=2)
        freeleech = await source.search("ubuntu", freeleech_only=True)
        return limited, freeleech

    limited, freeleech = run(go())
    assert len(limited) == 2
    assert [t.id for t in freeleech] == [2198651]


def test_search_numeric_category_ids_are_sent_in_feed_url(load_fixture):
    requests: list[httpx.Request] = []
    source = IptorrentsRssSource(rss_settings(), transport=feed_transport(load_fixture, requests))

    async def go():
        return await source.search("ubuntu", category="48, 101")

    results = run(go())
    assert len(results) == 4
    assert str(requests[0].url) == (
        "https://iptorrents.test/t.rss?u=2198649;tp=tpsecret123;48;101;q=ubuntu"
    )


def test_search_named_category_is_filtered_client_side(load_fixture):
    requests: list[httpx.Request] = []
    source = IptorrentsRssSource(rss_settings(), transport=feed_transport(load_fixture, requests))

    async def go():
        return await source.search("ubuntu", category="books")

    results = run(go())
    assert [t.id for t in results] == [2198652]
    assert "48" not in str(requests[0].url)
    assert str(requests[0].url).endswith(";tp=tpsecret123;q=ubuntu")


def test_search_works_without_uid_or_cookies(load_fixture):
    requests: list[httpx.Request] = []
    settings = rss_settings(uid=None)
    source = IptorrentsRssSource(settings, transport=feed_transport(load_fixture, requests))

    async def go():
        return await source.search("ubuntu")

    assert len(run(go())) == 4
    assert "cookie" not in requests[0].headers


# ---------------------------------------------------------------------------
# search() error paths
# ---------------------------------------------------------------------------


def test_search_404_means_bad_passkey():
    source = IptorrentsRssSource(rss_settings(), transport=status_transport(404))

    async def go():
        await source.search("ubuntu")

    with pytest.raises(AuthError, match="404"):
        run(go())


@pytest.mark.parametrize("status", [401, 403])
def test_search_unauthorized(status):
    source = IptorrentsRssSource(rss_settings(), transport=status_transport(status))

    async def go():
        await source.search("ubuntu")

    with pytest.raises(AuthError):
        run(go())


def test_search_rate_limited():
    source = IptorrentsRssSource(rss_settings(), transport=status_transport(429))

    async def go():
        await source.search("ubuntu")

    with pytest.raises(RateLimitError):
        run(go())


def test_search_server_error():
    source = IptorrentsRssSource(rss_settings(), transport=status_transport(502))

    async def go():
        await source.search("ubuntu")

    with pytest.raises(UpstreamError):
        run(go())


def test_search_html_response_is_auth_error(load_fixture):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=load_fixture("login_page.html"),
            headers={"content-type": "text/html"},
            request=request,
        )

    source = IptorrentsRssSource(rss_settings(), transport=httpx.MockTransport(handler))

    async def go():
        await source.search("ubuntu")

    with pytest.raises(AuthError, match="HTML"):
        run(go())


def test_search_malformed_xml_is_parse_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, text="<rss><channel><item>", headers=RSS_HEADERS, request=request
        )

    source = IptorrentsRssSource(rss_settings(), transport=httpx.MockTransport(handler))

    async def go():
        await source.search("ubuntu")

    with pytest.raises(ParseError):
        run(go())


def test_search_timeout_is_upstream_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    source = IptorrentsRssSource(rss_settings(), transport=httpx.MockTransport(handler))

    async def go():
        await source.search("ubuntu")

    with pytest.raises(UpstreamError, match="timed out"):
        run(go())


def test_search_connect_error_is_upstream_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    source = IptorrentsRssSource(rss_settings(), transport=httpx.MockTransport(handler))

    async def go():
        await source.search("ubuntu")

    with pytest.raises(UpstreamError):
        run(go())


# ---------------------------------------------------------------------------
# download_torrent()
# ---------------------------------------------------------------------------


def test_download_torrent_uses_passkey_and_content_disposition():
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

    source = IptorrentsRssSource(rss_settings(), transport=httpx.MockTransport(handler))

    async def go():
        return await source.download_torrent(2198649)

    download = run(go())
    assert download.torrent_id == 2198649
    assert download.filename == "Ubuntu.24.04.torrent"
    assert download.content == payload
    request = seen[0]
    assert request.url.path == "/download.php/2198649/2198649.torrent"
    assert request.url.params["torrent_pass"] == "tpsecret123"


def test_download_torrent_falls_back_to_id_filename_and_decodes_utf8_filename():
    def plain_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x", request=request)

    source = IptorrentsRssSource(rss_settings(), transport=httpx.MockTransport(plain_handler))
    assert run(source.download_torrent(7)).filename == "7.torrent"

    def utf8_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"x",
            headers={"content-disposition": "attachment; filename*=UTF-8''My%20Movie.torrent"},
            request=request,
        )

    source2 = IptorrentsRssSource(rss_settings(), transport=httpx.MockTransport(utf8_handler))
    assert run(source2.download_torrent(8)).filename == "My Movie.torrent"


def test_download_torrent_errors():
    async def call(transport, **overrides):
        source = IptorrentsRssSource(rss_settings(**overrides), transport=transport)
        return await source.download_torrent(5)

    with pytest.raises(NotFoundError):
        run(call(status_transport(404)))
    with pytest.raises(RateLimitError):
        run(call(status_transport(429)))
    with pytest.raises(AuthError, match="PASSKEY"):
        run(call(status_transport(200), passkey=None))

    def login_html(request: httpx.Request) -> httpx.Response:
        body = (
            '<html><body><form action="/login.php"><input name="username">'
            '<input type="password" name="password"></form></body></html>'
        )
        return httpx.Response(
            200, text=body, headers={"content-type": "text/html"}, request=request
        )

    with pytest.raises(AuthError, match="login"):
        run(call(httpx.MockTransport(login_html)))

    def error_html(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text="<html><body>Nope</body></html>",
            headers={"content-type": "text/html"},
            request=request,
        )

    with pytest.raises(ParseError):
        run(call(httpx.MockTransport(error_html)))

    # empty body is a ParseError, not NotFoundError
    source = IptorrentsRssSource(rss_settings(), transport=status_transport(200, content=b""))
    with pytest.raises(ParseError):
        run(source.download_torrent(5))


# ---------------------------------------------------------------------------
# get_torrent()
# ---------------------------------------------------------------------------


def test_get_torrent_requires_cookies():
    source = IptorrentsRssSource(
        rss_settings(pass_cookie=None, uid=None), transport=status_transport(200)
    )

    async def go():
        await source.get_torrent(12345)

    with pytest.raises(AuthError, match="IPTORRENTS_UID"):
        run(go())


def test_get_torrent_fetches_detail_page_with_cookies(load_fixture):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            text=load_fixture("torrent_detail.html"),
            headers={"content-type": "text/html"},
            request=request,
        )

    settings = rss_settings(pass_cookie="cookiepass", cf_clearance="cfvalue")
    source = IptorrentsRssSource(settings, transport=httpx.MockTransport(handler))

    async def go():
        return await source.get_torrent(12345)

    detail = run(go())
    assert detail.id == 12345
    assert detail.info_hash == "0123456789abcdef0123456789abcdef01234567"
    assert seen[0].url.path == "/t/12345/"
    cookie = seen[0].headers.get("cookie", "")
    assert (
        "uid=2198649" in cookie and "pass=cookiepass" in cookie and "cf_clearance=cfvalue" in cookie
    )


def test_get_torrent_not_found_and_login_wall(load_fixture):
    source404 = IptorrentsRssSource(rss_settings(pass_cookie="p"), transport=status_transport(404))

    async def go(source):
        return await source.get_torrent(12345)

    with pytest.raises(NotFoundError):
        run(go(source404))

    def login_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=load_fixture("login_page.html"),
            headers={"content-type": "text/html"},
            request=request,
        )

    source_login = IptorrentsRssSource(
        rss_settings(pass_cookie="p"), transport=httpx.MockTransport(login_handler)
    )
    with pytest.raises(AuthError):
        run(go(source_login))


def test_get_torrent_invalid_id():
    source = IptorrentsRssSource(rss_settings(pass_cookie="p"), transport=status_transport(200))
    with pytest.raises(NotFoundError):
        run(source.get_torrent(0))


# ---------------------------------------------------------------------------
# Lifecycle / factory
# ---------------------------------------------------------------------------


def test_injected_client_is_not_closed_by_source(load_fixture):
    client = httpx.AsyncClient(
        transport=feed_transport(load_fixture), base_url="https://iptorrents.test/"
    )
    source = IptorrentsRssSource(rss_settings(), client=client)

    async def go():
        await source.search("ubuntu")
        await source.aclose()

    run(go())
    assert client.is_closed is False
    run(client.aclose())


def test_factory_selects_rss_or_html():
    assert isinstance(create_source(rss_settings()), IptorrentsRssSource)
    assert isinstance(create_source(rss_settings(source="html")), IPTorrentsHtmlSource)
