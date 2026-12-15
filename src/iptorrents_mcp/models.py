"""Pydantic models shared by every torrent source, the MCP tools and the CLI."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SortField(str, Enum):
    """How results should be ordered."""

    RELEVANCE = "relevance"
    SEEDERS = "seeders"
    LEECHERS = "leechers"
    SIZE = "size"
    DOWNLOADS = "downloads"
    NAME = "name"
    AGE = "age"


_SORT_ALIASES: dict[str, SortField] = {
    "": SortField.RELEVANCE,
    "relevance": SortField.RELEVANCE,
    "default": SortField.RELEVANCE,
    "completed": SortField.DOWNLOADS,
    "snatched": SortField.DOWNLOADS,
}


def parse_sort(value: SortField | str | None) -> SortField:
    """Normalise a user-supplied sort value into a :class:`SortField`.

    Accepts the enum, its values (case-insensitive) and a few friendly aliases
    such as ``completed`` (the IPTorrents name for downloads). ``None`` and the
    empty string mean relevance (the site's default order).
    """
    if value is None:
        return SortField.RELEVANCE
    if isinstance(value, SortField):
        return value
    key = str(value).strip().lower()
    if key in _SORT_ALIASES:
        return _SORT_ALIASES[key]
    try:
        return SortField(key)
    except ValueError as exc:
        valid = ", ".join(f.value for f in SortField)
        raise ValueError(f"Unknown sort field {value!r}; expected one of: {valid}") from exc


class Torrent(BaseModel):
    """One torrent row / feed item."""

    id: int = Field(gt=0)
    name: str
    category: str = "Unknown"
    size: str = ""
    size_bytes: int | None = Field(default=None, ge=0)
    seeders: int = Field(default=0, ge=0)
    leechers: int = Field(default=0, ge=0)
    downloads: int = Field(default=0, ge=0)
    added: datetime | None = None
    added_raw: str | None = None
    freeleech: bool = False
    download_url: str
    details_url: str | None = None


class TorrentDetail(Torrent):
    """A torrent plus fields that only appear on its detail page."""

    info_hash: str | None = None
    description: str | None = None


class SearchQuery(BaseModel):
    """Validated search parameters shared by the MCP tool and the CLI."""

    model_config = ConfigDict(str_strip_whitespace=True)

    query: str = Field(min_length=1, description="Free-text search terms")
    category: str | None = Field(
        default=None,
        description="Numeric category id (sent to the site) or category name filter",
    )
    freeleech_only: bool = Field(default=False, description="Keep only freeleech torrents")
    sort: SortField = Field(default=SortField.SEEDERS, description="Result ordering")
    limit: int = Field(default=25, ge=1, le=100, description="Maximum number of results")

    @field_validator("sort", mode="before")
    @classmethod
    def _normalise_sort(cls, value: object) -> SortField:
        return parse_sort(value if value is not None else SortField.SEEDERS)

    @field_validator("category", mode="before")
    @classmethod
    def _normalise_category(cls, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None


class SearchResult(BaseModel):
    """What ``search_torrents`` returns: the effective query and its results."""

    query: SearchQuery
    results: list[Torrent]
    count: int


class TorrentDownload(BaseModel):
    """Raw payload returned by ``TorrentSource.download_torrent``."""

    torrent_id: int = Field(gt=0)
    filename: str
    content: bytes


class DownloadResult(BaseModel):
    """JSON-friendly download returned by the ``download_torrent`` MCP tool."""

    torrent_id: int
    filename: str
    size_bytes: int
    content_type: str = "application/x-bittorrent"
    encoding: Literal["base64"] = "base64"
    content_base64: str
