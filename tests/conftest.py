"""Shared fixtures: fixture-file loader and an in-memory fake TorrentSource."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from iptorrents_mcp.models import Torrent, TorrentDetail, TorrentDownload
from iptorrents_mcp.sources.base import TorrentSource

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def clean_iptorrents_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep developer credentials in the shell out of the tests."""
    for key in list(os.environ):
        if key.startswith("IPTORRENTS_"):
            monkeypatch.delenv(key, raising=False)


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES_DIR


@pytest.fixture
def load_fixture():
    """Return a function that reads a saved fixture by file name."""

    def _load(name: str) -> str:
        return (FIXTURES_DIR / name).read_text(encoding="utf-8")

    return _load


def make_torrent(torrent_id: int = 42, **overrides) -> Torrent:
    data = dict(
        id=torrent_id,
        name="Ubuntu 24.04 Desktop amd64",
        category="Movies/4K",
        size="1.23 GB",
        size_bytes=1320702444,
        seeders=730,
        leechers=12,
        downloads=1234,
        added=datetime(2025, 11, 2, 14, 23, 11, tzinfo=timezone.utc),
        added_raw="2025-11-02 14:23:11",
        freeleech=True,
        download_url=f"https://iptorrents.com/download.php/{torrent_id}/{torrent_id}.torrent",
        details_url=f"https://iptorrents.com/t/{torrent_id}/Ubuntu",
    )
    data.update(overrides)
    return Torrent(**data)


class FakeTorrentSource(TorrentSource):
    """In-memory double used by the tool and CLI tests (no network)."""

    def __init__(self) -> None:
        self.search_results = [
            make_torrent(42),
            make_torrent(
                43,
                name="The Office S01 1080p",
                category="TV",
                size="850.4 MB",
                size_bytes=891709030,
                seeders=210,
                leechers=45,
                downloads=9876,
                freeleech=False,
            ),
        ]
        self.detail = TorrentDetail(
            **make_torrent(42).model_dump(),
            info_hash="0123456789abcdef0123456789abcdef01234567",
            description="Ubuntu 24.04 Desktop amd64 ISO, verified checksums included.",
        )
        self.download = TorrentDownload(
            torrent_id=42, filename="ubuntu-24.04.torrent", content=b"d8:announce4:teste"
        )
        self.error: Exception | None = None
        self.calls: list[tuple[str, tuple, dict]] = []
        self.closed = False

    def _maybe_raise(self) -> None:
        if self.error is not None:
            raise self.error

    async def search(self, query, *, category=None, freeleech_only=False, sort="seeders", limit=25):
        self.calls.append(
            (
                "search",
                (query,),
                {
                    "category": category,
                    "freeleech_only": freeleech_only,
                    "sort": sort,
                    "limit": limit,
                },
            )
        )
        self._maybe_raise()
        return list(self.search_results)[: max(0, int(limit))]

    async def get_torrent(self, torrent_id):
        self.calls.append(("get_torrent", (torrent_id,), {}))
        self._maybe_raise()
        return self.detail.model_copy(update={"id": torrent_id})

    async def download_torrent(self, torrent_id):
        self.calls.append(("download_torrent", (torrent_id,), {}))
        self._maybe_raise()
        return self.download.model_copy(update={"torrent_id": torrent_id})

    async def aclose(self) -> None:
        self.closed = True


@pytest.fixture
def fake_source() -> FakeTorrentSource:
    return FakeTorrentSource()
