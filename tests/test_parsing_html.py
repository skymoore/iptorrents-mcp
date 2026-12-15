"""Offline parser tests against the saved HTML fixtures."""

from datetime import datetime, timezone

import pytest

from iptorrents_mcp.errors import AuthError, NotFoundError, ParseError
from iptorrents_mcp.models import SortField
from iptorrents_mcp.sources import parsing
from iptorrents_mcp.sources.iptorrents_html import SORT_TO_PARAM, sort_params

BASE = "https://iptorrents.com"


# ---------------------------------------------------------------------------
# Size parsing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.23 GB", int(round(1.23 * 1024**3))),
        ("850.4 MB", int(round(850.4 * 1024**2))),
        ("700 MiB", 700 * 1024**2),
        ("1.5 GiB", int(round(1.5 * 1024**3))),
        ("1024 B", 1024),
        ("512 KB", 512 * 1024),
        ("2 TB", 2 * 1024**4),
        ("1,234.5 MB", int(round(1234.5 * 1024**2))),
        ("1,5 GB", int(round(1.5 * 1024**3))),
        ("17.3GB", int(round(17.3 * 1024**3))),
        ("0 B", 0),
    ],
)
def test_parse_size(text, expected):
    assert parsing.parse_size(text) == expected


@pytest.mark.parametrize("text", ["", None, "abc", "GB", "1.2.3 GB", "12 XB", "1.5 MB extra", "?"])
def test_parse_size_invalid_returns_none(text):
    assert parsing.parse_size(text) is None


def test_format_size():
    assert parsing.format_size(0) == "0 B"
    assert parsing.format_size(1024) == "1.00 KB"
    assert parsing.format_size(1024**3) == "1.00 GB"
    assert parsing.format_size(None) == ""


def test_normalize_text_collapses_whitespace_and_nbsp():
    assert parsing.normalize_text("  1.23\n\t GB\xa0") == "1.23 GB"
    assert parsing.normalize_text(None) == ""


def test_parse_int_variants():
    assert parsing.parse_int("1,234") == 1234
    assert parsing.parse_int(" 730 ") == 730
    assert parsing.parse_int("12 seeders") == 12
    assert parsing.parse_int("") == 0
    assert parsing.parse_int("n/a") == 0


# ---------------------------------------------------------------------------
# Date parsing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2025-11-02 14:23:11", datetime(2025, 11, 2, 14, 23, 11, tzinfo=timezone.utc)),
        ("Added 2025-11-02 14:23", datetime(2025, 11, 2, 14, 23, tzinfo=timezone.utc)),
        ("2025-11-02", datetime(2025, 11, 2, tzinfo=timezone.utc)),
        ("02-11-2025 14:23:11", datetime(2025, 11, 2, 14, 23, 11, tzinfo=timezone.utc)),
        ("02.11.2025 14:23", datetime(2025, 11, 2, 14, 23, tzinfo=timezone.utc)),
        ("11/02/2025 14:23", datetime(2025, 11, 2, 14, 23, tzinfo=timezone.utc)),
        ("Nov 2, 2025 14:23", datetime(2025, 11, 2, 14, 23, tzinfo=timezone.utc)),
        ("2 Nov 2025", datetime(2025, 11, 2, tzinfo=timezone.utc)),
    ],
)
def test_parse_added_formats(text, expected):
    assert parsing.parse_added(text) == expected


@pytest.mark.parametrize(
    "text", ["", None, "3 hours ago", "yesterday", "2025-13-40 10:00", "not a date"]
)
def test_parse_added_unparseable(text):
    assert parsing.parse_added(text) is None


# ---------------------------------------------------------------------------
# Torrent id extraction / sort mapping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("href", "expected"),
    [
        ("/t/12345/Some-Name", 12345),
        ("/t/12345", 12345),
        ("https://iptorrents.com/t/2198649", 2198649),
        ("/download.php/999/File.torrent?id=999", 999),
        ("download.php/77/77.torrent", 77),
        ("/details.php?id=55", 55),
        ("/t?cat=72", None),
        ("", None),
        (None, None),
    ],
)
def test_extract_torrent_id(href, expected):
    assert parsing.extract_torrent_id(href) == expected


@pytest.mark.parametrize(
    ("sort", "expected"),
    [
        (SortField.RELEVANCE, {}),
        ("relevance", {}),
        (SortField.SEEDERS, {"o": "seeders"}),
        ("leechers", {"o": "leechers"}),
        ("size", {"o": "size"}),
        ("downloads", {"o": "completed"}),
        ("completed", {"o": "completed"}),
        ("name", {"o": "name"}),
        ("age", {"o": "age"}),
    ],
)
def test_sort_param_mapping(sort, expected):
    assert sort_params(sort) == expected
    assert SORT_TO_PARAM[SortField.DOWNLOADS] == "completed"


def test_sort_param_mapping_rejects_unknown():
    with pytest.raises(ValueError):
        sort_params("bogus")


# ---------------------------------------------------------------------------
# Search results page (header-mapped)
# ---------------------------------------------------------------------------


def test_parse_search_results_header_mapped(load_fixture):
    torrents = parsing.parse_search_page(load_fixture("search_results.html"), base_url=BASE)
    assert [t.id for t in torrents] == [12345, 12346, 12347, 12348]

    first = torrents[0]
    assert first.name == "Ubuntu 24.04 Desktop amd64"
    assert first.category == "Movies/4K"
    assert first.size == "1.23 GB"
    assert first.size_bytes == int(round(1.23 * 1024**3))
    assert first.seeders == 730
    assert first.leechers == 12
    assert first.downloads == 1234
    assert first.added == datetime(2025, 11, 2, 14, 23, 11, tzinfo=timezone.utc)
    assert first.added_raw == "2025-11-02 14:23:11"
    assert first.freeleech is False
    assert first.download_url == (
        "https://iptorrents.com/download.php/12345/Ubuntu-24.04-Desktop-amd64.torrent?id=12345"
    )
    assert first.details_url == "https://iptorrents.com/t/12345/Ubuntu-24.04-Desktop-amd64"

    # Freeleech badge (span.fl[title=Freeleech]) and separated size/downloads text.
    second = torrents[1]
    assert second.name == "The Office S01 1080p"
    assert second.category == "TV"
    assert second.size == "850.4 MB"
    assert second.size_bytes == int(round(850.4 * 1024**2))
    assert second.seeders == 210 and second.leechers == 45 and second.downloads == 9876
    assert second.freeleech is True
    assert second.download_url == (
        "https://iptorrents.com/download.php/12346/The.Office.S01.1080p.torrent?id=12346"
    )

    # The word "Freeleech" inside the torrent name alone is NOT a freeleech badge,
    # and a missing download anchor falls back to the constructed URL.
    third = torrents[2]
    assert third.name == "Freeleech Documentary 2025"
    assert third.freeleech is False
    assert third.download_url == "https://iptorrents.com/download.php/12347/12347.torrent"
    assert third.seeders == 88 and third.leechers == 4 and third.downloads == 1234

    fourth = torrents[3]
    assert fourth.category == "Games"
    assert fourth.name == "Half-Life 3"
    assert fourth.size == "512 MB"
    assert fourth.freeleech is False
    assert fourth.added == datetime(2025, 8, 1, 12, 0, tzinfo=timezone.utc)


def test_parse_search_results_respects_limit(load_fixture):
    torrents = parsing.parse_search_page(
        load_fixture("search_results.html"), base_url=BASE, limit=2
    )
    assert [t.id for t in torrents] == [12345, 12346]


def test_page_mentioning_sign_in_still_parses(load_fixture):
    html_text = load_fixture("search_results.html")
    assert "Sign in" in html_text  # regression guard for the old naive substring check
    torrents = parsing.parse_search_page(html_text, base_url=BASE)
    assert len(torrents) == 4


# ---------------------------------------------------------------------------
# Search results page (no header row -> positional heuristics)
# ---------------------------------------------------------------------------


def test_parse_search_results_without_header_uses_heuristics(load_fixture):
    torrents = parsing.parse_search_page(
        load_fixture("search_results_no_header.html"), base_url=BASE
    )
    assert [t.id for t in torrents] == [22222, 22223]

    matrix = torrents[0]
    assert matrix.name == "The Matrix 1999 1080p BluRay"
    assert matrix.category == "Movies"
    assert matrix.size == "2.15 GB"
    assert matrix.size_bytes == int(round(2.15 * 1024**3))
    assert matrix.seeders == 456
    assert matrix.leechers == 78
    assert matrix.downloads == 12345
    assert matrix.added == datetime(2025, 7, 4, 9, 30, tzinfo=timezone.utc)
    assert matrix.freeleech is False
    assert matrix.download_url == "https://iptorrents.com/download.php/22222/22222.torrent"

    breaking = torrents[1]
    assert breaking.category == "TV"
    assert breaking.size == "700.00 MB"
    assert breaking.seeders == 9 and breaking.leechers == 1 and breaking.downloads == 5
    assert breaking.freeleech is True  # span.fl text "Free"
    assert breaking.added == datetime(2025, 6, 1, 10, 0, tzinfo=timezone.utc)
    assert breaking.download_url == (
        "https://iptorrents.com/download.php/22223/Breaking.Bad.S01.torrent?id=22223"
    )


# ---------------------------------------------------------------------------
# Freeleech detection variants
# ---------------------------------------------------------------------------


def test_freeleech_from_row_class(load_fixture):
    html_text = load_fixture("search_results_no_header.html").replace(
        '<tr class="altrow1">', '<tr class="altrow1 freeleech">', 1
    )
    torrents = parsing.parse_search_page(html_text, base_url=BASE)
    assert torrents[0].freeleech is True
    assert torrents[1].freeleech is True


def test_freeleech_from_badge_text_and_icon(load_fixture):
    html_text = load_fixture("search_results.html")
    html_text = html_text.replace(
        '<div class="sub">Added 2025-09-15 20:00:00</div>',
        '<span class="badge">FreeLeech</span><div class="sub">Added 2025-09-15 20:00:00</div>',
    )
    torrents = parsing.parse_search_page(html_text, base_url=BASE)
    assert [t.freeleech for t in torrents] == [False, True, True, False]


def test_freeleech_from_icon_src(load_fixture):
    html_text = load_fixture("search_results.html").replace(
        '<a href="/t/12348/Half-Life-3">Half-Life 3</a>',
        '<a href="/t/12348/Half-Life-3">Half-Life 3</a><img src="/images/freeleech.png" alt="">',
    )
    torrents = parsing.parse_search_page(html_text, base_url=BASE)
    assert torrents[3].freeleech is True


# ---------------------------------------------------------------------------
# Empty / malformed / login pages
# ---------------------------------------------------------------------------


def test_empty_results_page(load_fixture):
    assert parsing.parse_search_page(load_fixture("empty_results.html"), base_url=BASE) == []


def test_garbage_rows_raise_parse_error(load_fixture):
    with pytest.raises(ParseError):
        parsing.parse_search_page(load_fixture("garbage_table.html"), base_url=BASE)


def test_login_page_raises_auth_error(load_fixture):
    with pytest.raises(AuthError, match="Not logged in"):
        parsing.parse_search_page(load_fixture("login_page.html"), base_url=BASE)


def test_missing_table_without_login_form_raises_parse_error(load_fixture):
    with pytest.raises(ParseError, match="No torrents table"):
        parsing.parse_search_page(load_fixture("no_table.html"), base_url=BASE)


@pytest.mark.parametrize("html_text", ["", "   ", "\n"])
def test_empty_html_raises_parse_error(html_text):
    with pytest.raises(ParseError):
        parsing.parse_search_page(html_text, base_url=BASE)


def test_login_detection_helpers(load_fixture):
    login_doc = parsing.load_html(load_fixture("login_page.html"))
    assert parsing.has_login_form(login_doc) is True
    assert parsing.looks_like_login_page(login_doc) is True

    results_doc = parsing.load_html(load_fixture("search_results.html"))
    assert parsing.has_login_form(results_doc) is False
    assert parsing.looks_like_login_page(results_doc, load_fixture("search_results.html")) is False

    no_table_doc = parsing.load_html(load_fixture("no_table.html"))
    assert parsing.has_login_form(no_table_doc) is False
    assert parsing.looks_like_login_page(no_table_doc, load_fixture("no_table.html")) is False


def test_login_form_by_username_input_only():
    html_text = (
        '<html><body><form action="/x" method="post">'
        '<input name="username"><input type="password" name="pw"></form></body></html>'
    )
    doc = parsing.load_html(html_text)
    assert parsing.has_login_form(doc) is True


def test_search_form_without_password_is_not_login():
    html_text = '<html><body><form action="/t" method="get"><input name="q"></form></body></html>'
    assert parsing.has_login_form(parsing.load_html(html_text)) is False


# ---------------------------------------------------------------------------
# Detail page
# ---------------------------------------------------------------------------


def test_parse_detail_page(load_fixture):
    detail = parsing.parse_detail_page(
        load_fixture("torrent_detail.html"), base_url=BASE, torrent_id=12345
    )
    assert detail.id == 12345
    assert detail.name == "Ubuntu 24.04 Desktop amd64"
    assert detail.category == "Movies/4K"
    assert detail.size_bytes == int(round(1.23 * 1024**3))
    assert detail.seeders == 730 and detail.leechers == 12 and detail.downloads == 1234
    assert detail.info_hash == "0123456789abcdef0123456789abcdef01234567"
    assert detail.description == "Ubuntu 24.04 Desktop amd64 ISO, verified checksums included."
    assert detail.download_url.startswith("https://iptorrents.com/download.php/12345/")


def test_parse_detail_page_missing_torrent_is_not_found(load_fixture):
    with pytest.raises(NotFoundError):
        parsing.parse_detail_page(
            load_fixture("torrent_detail.html"), base_url=BASE, torrent_id=99999
        )


def test_parse_detail_page_login_wall(load_fixture):
    with pytest.raises(AuthError):
        parsing.parse_detail_page(load_fixture("login_page.html"), base_url=BASE, torrent_id=12345)


def test_parse_detail_page_without_table_is_not_found(load_fixture):
    with pytest.raises(NotFoundError):
        parsing.parse_detail_page(load_fixture("no_table.html"), base_url=BASE, torrent_id=12345)
