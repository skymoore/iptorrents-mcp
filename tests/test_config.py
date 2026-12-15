"""Settings tests: env prefix, IPTORRENTS_PASS alias, .env loading, validation."""

import pytest

from iptorrents_mcp.config import Settings, load_settings
from iptorrents_mcp.errors import AuthError


def test_defaults():
    settings = Settings(_env_file=None)
    assert settings.source == "rss"
    assert settings.base_url == "https://iptorrents.com"
    assert settings.host == "127.0.0.1"
    assert settings.port == 8765
    assert settings.path == "/mcp"
    assert settings.timeout == 30.0
    assert settings.uid is None and settings.pass_cookie is None and settings.passkey is None
    assert settings.mcp_url == "http://127.0.0.1:8765/mcp"


def test_env_prefix_and_pass_alias(monkeypatch):
    monkeypatch.setenv("IPTORRENTS_UID", "2198649")
    monkeypatch.setenv("IPTORRENTS_PASS", "cookiepass")
    monkeypatch.setenv("IPTORRENTS_CF_CLEARANCE", "cfvalue")
    monkeypatch.setenv("IPTORRENTS_PASSKEY", "tpvalue")
    monkeypatch.setenv("IPTORRENTS_SOURCE", "html")
    monkeypatch.setenv("IPTORRENTS_BASE_URL", "https://iptorrents.example/")
    monkeypatch.setenv("IPTORRENTS_HOST", "0.0.0.0")
    monkeypatch.setenv("IPTORRENTS_PORT", "9000")
    monkeypatch.setenv("IPTORRENTS_PATH", "custom/mcp")
    monkeypatch.setenv("IPTORRENTS_TIMEOUT", "12.5")

    settings = Settings(_env_file=None)
    assert settings.uid == "2198649"
    assert settings.pass_cookie == "cookiepass"
    assert settings.cf_clearance == "cfvalue"
    assert settings.passkey == "tpvalue"
    assert settings.source == "html"
    assert settings.base_url == "https://iptorrents.example"  # trailing slash stripped
    assert settings.host == "0.0.0.0"
    assert settings.port == 9000
    assert settings.path == "/custom/mcp"
    assert settings.timeout == 12.5
    assert settings.mcp_url == "http://0.0.0.0:9000/custom/mcp"


def test_settings_constructed_by_field_name():
    settings = Settings(
        _env_file=None,
        uid="u",
        pass_cookie="p",
        passkey="tp",
        source="rss",
        base_url="https://iptorrents.test",
    )
    assert settings.pass_cookie == "p"
    assert settings.cookies() == {"uid": "u", "pass": "p"}


def test_empty_strings_become_none(monkeypatch):
    monkeypatch.setenv("IPTORRENTS_UID", "  ")
    monkeypatch.setenv("IPTORRENTS_PASSKEY", "")
    settings = Settings(_env_file=None)
    assert settings.uid is None
    assert settings.passkey is None


def test_cookies_includes_optional_cf_clearance():
    settings = Settings(_env_file=None, uid="u", pass_cookie="p", cf_clearance="cf")
    assert settings.cookies() == {"uid": "u", "pass": "p", "cf_clearance": "cf"}
    assert Settings(_env_file=None).cookies() == {}


def test_secrets_are_hidden_from_repr():
    settings = Settings(
        _env_file=None, uid="theuid", pass_cookie="thepass", passkey="thekey", cf_clearance="thecf"
    )
    text = repr(settings)
    assert "thepass" not in text and "thekey" not in text and "thecf" not in text


def test_require_cookie_credentials():
    with pytest.raises(AuthError) as excinfo:
        Settings(_env_file=None, uid="u").require_cookie_credentials()
    assert "IPTORRENTS_PASS" in str(excinfo.value)
    Settings(_env_file=None, uid="u", pass_cookie="p").require_cookie_credentials()


def test_require_passkey():
    with pytest.raises(AuthError, match="IPTORRENTS_PASSKEY"):
        Settings(_env_file=None).require_passkey()
    assert Settings(_env_file=None, passkey="tp").require_passkey() == "tp"


def test_invalid_base_url_and_port():
    with pytest.raises(ValueError):
        Settings(_env_file=None, base_url="iptorrents.com")
    with pytest.raises(ValueError):
        Settings(_env_file=None, port=70000)


def test_load_settings_from_explicit_env_file(tmp_path, monkeypatch):
    env_file = tmp_path / "custom.env"
    env_file.write_text(
        "IPTORRENTS_PASSKEY=file-passkey\n"
        "IPTORRENTS_UID=file-uid\n"
        "IPTORRENTS_SOURCE=html\n"
        "IPTORRENTS_PORT=9100\n",
        encoding="utf-8",
    )
    settings = load_settings(env_file)
    assert settings.passkey == "file-passkey"
    assert settings.uid == "file-uid"
    assert settings.source == "html"
    assert settings.port == 9100


def test_load_settings_missing_env_file_is_fine(tmp_path):
    settings = load_settings(tmp_path / "does-not-exist.env")
    assert settings.source == "rss"
