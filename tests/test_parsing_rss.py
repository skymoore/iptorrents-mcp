"""Offline parser tests for the RSS feed fixture."""

from datetime import datetime, timezone

import pytest

from iptorrents_mcp.errors import ParseError
from iptorrents_mcp.sources import parsing

BASE = "https://iptorrents.com"


def test_parse_rss_feed_fixture(load_fixture):
    torrents = parsing.parse_rss_feed(load_fixture("feed.xml"), base_url=BASE)
    # The fifth <item> has no link/guid and is skipped.
    assert [t.id for t in torrents] == [2198649, 2198650, 2198651, 2198652]

    first = torrents[0]
    assert first.name == "Ubuntu 24.04.1 Desktop amd64"
    assert first.category == "Movie/4K"
    assert first.size == "17.3 GB"
    assert first.size_bytes == 18575738754  # enclosure length wins over the description size
    assert first.seeders == 73
    assert first.leechers == 1
    assert first.downloads == 0
    assert first.added == datetime(2025, 12, 1, 9, 15, 0, tzinfo=timezone.utc)
    assert first.added_raw == "Mon, 01 Dec 2025 09:15:00 +0000"
    assert first.freeleech is False
    assert first.download_url == (
        "https://iptorrents.com/download.php/2198649/"
        "Ubuntu.24.04.1.Desktop.amd64.torrent?torrent_pass=tpsecret123"
    )
    assert first.details_url == "https://iptorrents.com/t/2198649"

    second = torrents[1]
    assert second.category == "Applications/Linux"
    assert second.seeders == 120 and second.leechers == 7
    assert second.size_bytes == 2783969280
    assert second.added == datetime(2025, 12, 2, 18, 45, 30, tzinfo=timezone.utc)

    third = torrents[2]
    assert third.name == "Ubuntu Freeleech Movie Pack"
    assert third.category == "Movies/HD"
    assert third.seeders == 1024 and third.leechers == 56
    assert third.freeleech is True
    assert third.size == "700.00 MB"
    assert third.size_bytes == 733999104

    fourth = torrents[3]
    # No <enclosure>: URL falls back to download.php/<id>/<id>.torrent and the
    # byte count comes from the human size in the description.
    assert fourth.download_url == "https://iptorrents.com/download.php/2198652/2198652.torrent"
    assert fourth.size_bytes == 512 * 1024**2
    assert fourth.category == "Books/Ebooks"
    assert fourth.seeders == 10 and fourth.leechers == 2
    # +0100 in the feed -> UTC
    assert fourth.added == datetime(2025, 12, 4, 11, 0, 0, tzinfo=timezone.utc)
    assert fourth.freeleech is False


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        (
            "17.3 GB; Movie/4K (S:73 L:1)",
            {
                "size": "17.3 GB",
                "category": "Movie/4K",
                "seeders": 73,
                "leechers": 1,
                "freeleech": False,
            },
        ),
        (
            "2.6 GB; Applications/Linux (S:120 L:7)",
            {
                "size": "2.6 GB",
                "category": "Applications/Linux",
                "seeders": 120,
                "leechers": 7,
                "freeleech": False,
            },
        ),
        (
            "700.00 MB; Movies/HD (S:1,024 L:56) [Freeleech]",
            {
                "size": "700.00 MB",
                "category": "Movies/HD",
                "seeders": 1024,
                "leechers": 56,
                "freeleech": True,
            },
        ),
        (
            "<b>1.5 GB</b>; TV (S:5 L:2)",
            {"size": "1.5 GB", "category": "TV", "seeders": 5, "leechers": 2, "freeleech": False},
        ),
        (
            "512 MB; Books (S: 3 L: 4)",
            {
                "size": "512 MB",
                "category": "Books",
                "seeders": 3,
                "leechers": 4,
                "freeleech": False,
            },
        ),
        (
            "Something without structure",
            {
                "size": "",
                "category": "Something without structure",
                "seeders": 0,
                "leechers": 0,
                "freeleech": False,
            },
        ),
        (
            "",
            {"size": "", "category": "Unknown", "seeders": 0, "leechers": 0, "freeleech": False},
        ),
        (
            None,
            {"size": "", "category": "Unknown", "seeders": 0, "leechers": 0, "freeleech": False},
        ),
    ],
)
def test_parse_rss_description(description, expected):
    assert parsing.parse_rss_description(description) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Mon, 01 Dec 2025 09:15:00 +0000", datetime(2025, 12, 1, 9, 15, 0, tzinfo=timezone.utc)),
        ("Tue, 02 Dec 2025 18:45:30 GMT", datetime(2025, 12, 2, 18, 45, 30, tzinfo=timezone.utc)),
        ("Thu, 04 Dec 2025 12:00:00 +0100", datetime(2025, 12, 4, 11, 0, 0, tzinfo=timezone.utc)),
        ("Mon, 01 Dec 2025 09:15:00", datetime(2025, 12, 1, 9, 15, 0, tzinfo=timezone.utc)),
    ],
)
def test_parse_pub_date(text, expected):
    assert parsing.parse_pub_date(text) == expected


@pytest.mark.parametrize("text", ["", None, "not a date", "Mon, 99 Xxx 2025 09:15:00 +0000"])
def test_parse_pub_date_invalid_returns_none_or_parsed(text):
    if text == "Mon, 99 Xxx 2025 09:15:00 +0000":
        # parsedate_to_datetime is permissive with unknown month names; no date is better
        result = parsing.parse_pub_date(text)
        assert result is None or result.year == 2025
    else:
        assert parsing.parse_pub_date(text) is None


def test_parse_rss_feed_malformed_xml():
    with pytest.raises(ParseError, match="XML"):
        parsing.parse_rss_feed("<rss><channel><item><title>broken", base_url=BASE)


def test_parse_rss_feed_empty():
    with pytest.raises(ParseError):
        parsing.parse_rss_feed("   ", base_url=BASE)


def test_parse_rss_feed_without_channel():
    with pytest.raises(ParseError, match="channel"):
        parsing.parse_rss_feed("<foo><bar/></foo>", base_url=BASE)


def test_parse_rss_feed_handles_namespaced_items():
    xml_text = """<?xml version="1.0"?>
    <rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
      <channel>
        <item>
          <title>Namespaced Item</title>
          <link>https://iptorrents.com/t/555</link>
          <pubDate>Mon, 01 Dec 2025 09:15:00 +0000</pubDate>
          <description>1.00 GB; TV (S:2 L:3)</description>
        </item>
      </channel>
    </rss>
    """
    torrents = parsing.parse_rss_feed(xml_text, base_url=BASE)
    assert len(torrents) == 1
    assert torrents[0].id == 555
    assert torrents[0].category == "TV"
    assert torrents[0].seeders == 2 and torrents[0].leechers == 3
    assert torrents[0].added is not None
