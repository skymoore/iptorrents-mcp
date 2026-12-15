"""Click CLI tests with the source replaced by the fake torrrent source."""

import json
from datetime import datetime, timezone

import pytest
from click.testing import CliRunner

import iptorrents_mcp.cli as cli_module
from iptorrents_mcp.cli import exit_code_for, main
from iptorrents_mcp.errors import (
    AuthError,
    NotFoundError,
    ParseError,
    RateLimitError,
    UpstreamError,
)
from iptorrents_mcp.models import SortField


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def use_fake(monkeypatch, fake_source):
    def _use() -> None:
        monkeypatch.setattr(cli_module, "build_source", lambda settings: fake_source)

    _use()
    return fake_source


def test_help_lists_commands(runner):
    result = runner.invoke(main, ["--help"])
    assert result.exit_code == 0
    for command in ("serve", "search", "get", "download"):
        assert command in result.output


def test_search_help_lists_options(runner):
    result = runner.invoke(main, ["search", "--help"])
    assert result.exit_code == 0
    for option in ("--category", "--freeleech", "--sort", "--limit", "--json", "QUERY"):
        assert option in result.output


def test_version(runner):
    result = runner.invoke(main, ["--version"])
    assert result.exit_code == 0
    assert "0.1.0" in result.output


def test_search_human_output(runner, use_fake):
    result = runner.invoke(main, ["search", "ubuntu"])
    assert result.exit_code == 0, result.output
    assert "12345" not in result.output  # fake results use ids 42 and 43
    assert "42" in result.output
    assert "Ubuntu 24.04 Desktop amd64" in result.output
    assert "2 result(s)" in result.output
    assert "[FL]" in result.output

    name, args, kwargs = use_fake.calls[-1]
    assert name == "search"
    assert args == ("ubuntu",)
    assert kwargs == {
        "category": None,
        "freeleech_only": False,
        "sort": SortField.SEEDERS,
        "limit": 25,
    }


def test_search_json_output_and_options(runner, use_fake):
    result = runner.invoke(
        main,
        [
            "search",
            "ubuntu",
            "--category",
            "TV",
            "--freeleech",
            "--sort",
            "completed",
            "--limit",
            "5",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["count"] == 2
    assert payload["query"]["category"] == "TV"
    assert payload["query"]["freeleech_only"] is True
    assert payload["query"]["sort"] == "downloads"
    assert payload["query"]["limit"] == 5
    assert [row["id"] for row in payload["results"]] == [42, 43]
    assert payload["results"][0]["freeleech"] is True

    _, _, kwargs = use_fake.calls[-1]
    assert kwargs["category"] == "TV"
    assert kwargs["freeleech_only"] is True
    assert kwargs["sort"] is SortField.DOWNLOADS
    assert kwargs["limit"] == 5


def test_search_empty_results_message(runner, use_fake):
    use_fake.search_results = []
    result = runner.invoke(main, ["search", "nothing"])
    assert result.exit_code == 0
    assert "No results" in result.output


def test_search_bad_arguments(runner, use_fake):
    assert runner.invoke(main, ["search", "   "]).exit_code == 2
    assert runner.invoke(main, ["search", "ubuntu", "--limit", "0"]).exit_code == 2
    assert runner.invoke(main, ["search", "ubuntu", "--limit", "500"]).exit_code == 2
    assert runner.invoke(main, ["search", "ubuntu", "--sort", "bogus"]).exit_code == 2


def test_search_limit_bounds(runner, use_fake):
    result = runner.invoke(main, ["search", "ubuntu", "--limit", "1"])
    assert result.exit_code == 0
    assert use_fake.calls[-1][2]["limit"] == 1


def test_get_human_and_json(runner, use_fake):
    result = runner.invoke(main, ["get", "42"])
    assert result.exit_code == 0, result.output
    assert "ID:           42" in result.output
    assert "Info hash:    0123456789abcdef0123456789abcdef01234567" in result.output
    assert use_fake.calls[-1] == ("get_torrent", (42,), {})

    result_json = runner.invoke(main, ["get", "43", "--json"])
    assert result_json.exit_code == 0
    payload = json.loads(result_json.output)
    assert payload["id"] == 43
    assert payload["name"] == "Ubuntu 24.04 Desktop amd64"


def test_download_to_explicit_file(runner, use_fake, tmp_path):
    target = tmp_path / "sub" / "out.torrent"
    result = runner.invoke(main, ["download", "42", "-o", str(target)])
    assert result.exit_code == 0, result.output
    assert target.read_bytes() == use_fake.download.content
    assert "Saved" in result.output
    assert use_fake.calls[-1] == ("download_torrent", (42,), {})


def test_download_to_directory_uses_remote_filename(runner, use_fake, tmp_path):
    outdir = tmp_path / "torrents"
    outdir.mkdir()
    result = runner.invoke(main, ["download", "42", "-o", str(outdir)])
    assert result.exit_code == 0, result.output
    saved = outdir / "ubuntu-24.04.torrent"
    assert saved.read_bytes() == use_fake.download.content


def test_download_default_path_uses_remote_filename(runner, use_fake, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(main, ["download", "42"])
    assert result.exit_code == 0, result.output
    assert (tmp_path / "ubuntu-24.04.torrent").read_bytes() == use_fake.download.content


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (AuthError("bad cookies"), 2),
        (NotFoundError("missing"), 3),
        (RateLimitError("slow"), 4),
        (ParseError("odd page"), 5),
        (UpstreamError("down"), 6),
    ],
)
def test_error_exit_codes(runner, use_fake, error, code):
    use_fake.error = error
    for argv in (["search", "ubuntu"], ["get", "42"], ["download", "42"]):
        result = runner.invoke(main, argv)
        assert result.exit_code == code, (argv, result.output)
        assert f"Error: {type(error).__name__}: {error}" in result.output


def test_exit_code_for_uses_mro():
    class CustomAuth(AuthError):
        pass

    assert exit_code_for(AuthError("x")) == 2
    assert exit_code_for(CustomAuth("x")) == 2
    assert exit_code_for(ValueError("x")) == 1
