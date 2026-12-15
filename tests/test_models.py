from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from iptorrents_mcp.models import SearchQuery, SortField, Torrent, parse_sort
from iptorrents_mcp.sources.base import sort_torrents
from tests.conftest import make_torrent


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (SortField.SEEDERS, SortField.SEEDERS),
        ("seeders", SortField.SEEDERS),
        ("SEEDERS", SortField.SEEDERS),
        ("  age ", SortField.AGE),
        ("completed", SortField.DOWNLOADS),
        ("snatched", SortField.DOWNLOADS),
        ("downloads", SortField.DOWNLOADS),
        ("relevance", SortField.RELEVANCE),
        ("", SortField.RELEVANCE),
        (None, SortField.RELEVANCE),
    ],
)
def test_parse_sort_accepts_values_and_aliases(value, expected):
    assert parse_sort(value) is expected


def test_parse_sort_rejects_unknown_values():
    with pytest.raises(ValueError) as excinfo:
        parse_sort("popularity")
    message = str(excinfo.value)
    assert "popularity" in message
    assert "seeders" in message and "age" in message


def test_search_query_validates_and_normalises():
    query = SearchQuery(query="  matrix  ", category="  ", sort="completed", limit=10)
    assert query.query == "matrix"
    assert query.category is None
    assert query.sort is SortField.DOWNLOADS
    assert query.limit == 10
    assert query.freeleech_only is False


def test_search_query_defaults():
    query = SearchQuery(query="ubuntu")
    assert query.sort is SortField.SEEDERS
    assert query.limit == 25
    assert query.category is None
    assert query.freeleech_only is False


@pytest.mark.parametrize(
    "kwargs",
    [{"query": ""}, {"query": "   "}, {"query": "x", "limit": 0}, {"query": "x", "limit": 101}],
)
def test_search_query_rejects_bad_input(kwargs):
    with pytest.raises(ValidationError):
        SearchQuery(**kwargs)


def test_torrent_rejects_negative_counts_and_zero_id():
    with pytest.raises(ValidationError):
        make_torrent(id=0)
    with pytest.raises(ValidationError):
        make_torrent(seeders=-1)


def test_torrent_serialises_to_json():
    torrent = make_torrent()
    payload = torrent.model_dump(mode="json")
    assert payload["id"] == 42
    assert payload["added"].startswith("2025-11-02T14:23:11")
    assert payload["size_bytes"] == 1320702444
    assert payload["freeleech"] is True


def test_torrent_allows_unknown_size_bytes():
    torrent = make_torrent(size="?", size_bytes=None)
    assert torrent.size_bytes is None


def test_sort_torrents_client_side_ordering():
    a = make_torrent(
        1,
        name="beta",
        seeders=5,
        leechers=50,
        downloads=1,
        size_bytes=300,
        added=datetime(2025, 1, 1, tzinfo=timezone.utc),
    )
    b = make_torrent(
        2,
        name="Alpha",
        seeders=50,
        leechers=5,
        downloads=30,
        size_bytes=100,
        added=datetime(2025, 3, 1, tzinfo=timezone.utc),
    )
    c = make_torrent(
        3, name="gamma", seeders=10, leechers=10, downloads=10, size_bytes=200, added=None
    )
    items = [a, b, c]
    assert [t.id for t in sort_torrents(items, "seeders")] == [2, 3, 1]
    assert [t.id for t in sort_torrents(items, "leechers")] == [1, 3, 2]
    assert [t.id for t in sort_torrents(items, "downloads")] == [2, 3, 1]
    assert [t.id for t in sort_torrents(items, "size")] == [1, 3, 2]
    assert [t.id for t in sort_torrents(items, "name")] == [2, 1, 3]
    assert [t.id for t in sort_torrents(items, "age")] == [2, 1, 3]
    assert [t.id for t in sort_torrents(items, "relevance")] == [1, 2, 3]


def test_torrent_exported_from_package():
    assert Torrent is not None
