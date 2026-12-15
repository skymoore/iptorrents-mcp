"""Typed errors raised by iptorrents-mcp."""

from __future__ import annotations


class IptorrentsError(Exception):
    """Base class for every error raised by this package."""


class AuthError(IptorrentsError):
    """Credentials are missing, rejected, or the session is not logged in."""


class ParseError(IptorrentsError):
    """The remote page or feed did not have the expected structure."""


class NotFoundError(IptorrentsError):
    """The requested torrent does not exist."""


class RateLimitError(IptorrentsError):
    """The tracker asked us to slow down (HTTP 429)."""


class UpstreamError(IptorrentsError):
    """Network failure or unexpected HTTP status from the tracker."""
