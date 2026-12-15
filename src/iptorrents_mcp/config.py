"""Settings loaded from ``IPTORRENTS_*`` environment variables and ``.env``."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from iptorrents_mcp.errors import AuthError

DEFAULT_BASE_URL = "https://iptorrents.com"
DEFAULT_USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:124.0) Gecko/20100101 Firefox/124.0"


class Settings(BaseSettings):
    """Runtime configuration.

    Every field can be set from the environment with the ``IPTORRENTS_``
    prefix (for example ``IPTORRENTS_PASSKEY`` or ``IPTORRENTS_SOURCE=html``)
    or from a ``.env`` file. ``IPTORRENTS_PASS`` is the HTML cookie ``pass``.
    """

    model_config = SettingsConfigDict(
        env_prefix="IPTORRENTS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    # Credentials
    uid: str | None = Field(
        default=None, repr=False, description="Cookie uid (also the RSS feed 'u' value)"
    )
    pass_cookie: str | None = Field(
        default=None,
        repr=False,
        description="Cookie pass (HTML source)",
        validation_alias=AliasChoices("IPTORRENTS_PASS", "pass_cookie"),
    )
    cf_clearance: str | None = Field(
        default=None, repr=False, description="Optional cf_clearance cookie"
    )
    passkey: str | None = Field(default=None, repr=False, description="RSS feed passkey ('tp')")

    # Behaviour
    source: Literal["rss", "html"] = Field(
        default="rss", description="Which TorrentSource backend to use"
    )
    base_url: str = Field(default=DEFAULT_BASE_URL, description="IPTorrents base URL")
    host: str = Field(default="127.0.0.1", description="HTTP bind host for the MCP server")
    port: int = Field(default=8765, ge=1, le=65535, description="HTTP bind port for the MCP server")
    path: str = Field(default="/mcp", description="HTTP path of the MCP endpoint")
    timeout: float = Field(default=30.0, gt=0, description="HTTP timeout in seconds")
    user_agent: str = Field(default=DEFAULT_USER_AGENT, description="User-Agent header")

    @field_validator("uid", "pass_cookie", "cf_clearance", "passkey", mode="before")
    @classmethod
    def _empty_to_none(cls, value: object) -> object:
        if isinstance(value, str):
            text = value.strip()
            return text or None
        return value

    @field_validator("base_url")
    @classmethod
    def _normalise_base_url(cls, value: str) -> str:
        text = value.strip().rstrip("/")
        if not text.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        return text

    @field_validator("path")
    @classmethod
    def _normalise_path(cls, value: str) -> str:
        text = value.strip() or "/mcp"
        return text if text.startswith("/") else f"/{text}"

    def cookies(self) -> dict[str, str]:
        """Cookie jar values for requests (omits anything unset)."""
        jar: dict[str, str] = {}
        if self.uid:
            jar["uid"] = self.uid
        if self.pass_cookie:
            jar["pass"] = self.pass_cookie
        if self.cf_clearance:
            jar["cf_clearance"] = self.cf_clearance
        return jar

    def require_cookie_credentials(self) -> None:
        """Raise :class:`AuthError` unless uid and pass cookies are configured."""
        missing = [
            name
            for name, value in (("IPTORRENTS_UID", self.uid), ("IPTORRENTS_PASS", self.pass_cookie))
            if not value
        ]
        if missing:
            raise AuthError(
                "Missing IPTorrents cookie credentials: "
                + ", ".join(missing)
                + ". Export them (or put them in .env) with values copied from a signed-in browser session."
            )

    def require_passkey(self) -> str:
        """Return the RSS passkey or raise :class:`AuthError`."""
        if not self.passkey:
            raise AuthError(
                "Missing IPTORRENTS_PASSKEY (the RSS feed passkey 'tp'). "
                "Generate it at IPTorrents -> Settings -> RSS / getrss.php, or set IPTORRENTS_SOURCE=html."
            )
        return self.passkey

    @property
    def mcp_url(self) -> str:
        """URL the streamable-http MCP endpoint listens on."""
        return f"http://{self.host}:{self.port}{self.path}"


def load_settings(env_file: str | Path | None = None) -> Settings:
    """Load settings, reading ``env_file`` (default ``./.env``) via python-dotenv first."""
    env_path = Path(env_file) if env_file is not None else Path(".env")
    dotenv_path = env_path if env_path.is_file() else None
    if dotenv_path is not None:
        load_dotenv(dotenv_path=dotenv_path, override=False)
    return Settings(_env_file=dotenv_path)


def get_settings() -> Settings:
    """Alias for :func:`load_settings` with default arguments."""
    return load_settings()
