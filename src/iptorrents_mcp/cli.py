"""Click CLI: ``iptorrents serve | search | get | download``."""

from __future__ import annotations

import asyncio
from pathlib import Path

import click
from pydantic import ValidationError

from iptorrents_mcp import __version__
from iptorrents_mcp.config import Settings, load_settings
from iptorrents_mcp.errors import (
    AuthError,
    IptorrentsError,
    NotFoundError,
    ParseError,
    RateLimitError,
    UpstreamError,
)
from iptorrents_mcp.models import SearchQuery, SearchResult, Torrent, TorrentDetail
from iptorrents_mcp.server import run_server
from iptorrents_mcp.sources import TorrentSource, create_source

EXIT_CODES: dict[type[Exception], int] = {
    AuthError: 2,
    NotFoundError: 3,
    RateLimitError: 4,
    ParseError: 5,
    UpstreamError: 6,
    IptorrentsError: 1,
}

SORT_CHOICES = ["relevance", "seeders", "leechers", "size", "downloads", "completed", "name", "age"]


def build_source(settings: Settings) -> TorrentSource:
    """Construct the configured source (separate function so tests can monkeypatch it)."""
    return create_source(settings)


def exit_code_for(exc: BaseException) -> int:
    """Map an exception to the CLI exit code (uses the MRO for subclasses)."""
    for cls in type(exc).__mro__:
        if cls in EXIT_CODES:
            return EXIT_CODES[cls]
    return 1


def _fail(ctx: click.Context, exc: Exception) -> None:
    click.echo(f"Error: {type(exc).__name__}: {exc}", err=True)
    ctx.exit(exit_code_for(exc))


def _format_torrent(torrent: Torrent) -> str:
    flags = " [FL]" if torrent.freeleech else ""
    size = torrent.size or "?"
    added = torrent.added.strftime("%Y-%m-%d") if torrent.added else "-"
    return (
        f"{torrent.id:<9} {torrent.seeders:>5}/{torrent.leechers:<5} {size:>10}  "
        f"{torrent.category:<18.18} {added}  {torrent.name}{flags}"
    )


def _format_search_result(result: SearchResult) -> str:
    if not result.results:
        return f"No results for {result.query.query!r}."
    header = f"{'ID':<9} {'S/L':>11} {'SIZE':>10}  {'CATEGORY':<18} {'ADDED':<10}  NAME"
    lines = [header, "-" * len(header)]
    lines.extend(_format_torrent(t) for t in result.results)
    lines.append(f"{result.count} result(s)")
    return "\n".join(lines)


def _format_torrent_detail(detail: TorrentDetail) -> str:
    lines = [
        f"ID:           {detail.id}",
        f"Name:         {detail.name}",
        f"Category:     {detail.category}",
        f"Size:         {detail.size} ({detail.size_bytes if detail.size_bytes is not None else '?'} bytes)",
        f"Seeders:      {detail.seeders}",
        f"Leechers:     {detail.leechers}",
        f"Downloads:    {detail.downloads}",
        f"Added:        {detail.added.isoformat() if detail.added else '-'}",
        f"Freeleech:    {'yes' if detail.freeleech else 'no'}",
        f"Info hash:    {detail.info_hash or '-'}",
        f"Download URL: {detail.download_url}",
        f"Details URL:  {detail.details_url or '-'}",
    ]
    if detail.description:
        description = detail.description
        if len(description) > 500:
            description = description[:500] + "..."
        lines.append(f"Description:  {description}")
    return "\n".join(lines)


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="iptorrents")
@click.option(
    "--env-file",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Load configuration from this .env file instead of ./.env.",
)
@click.pass_context
def main(ctx: click.Context, env_file: Path | None) -> None:
    """Search, inspect and download IPTorrents torrents, or run the MCP server."""
    ctx.ensure_object(dict)
    ctx.obj["settings"] = load_settings(env_file)


@main.command()
@click.option("--host", default=None, help="Bind host (default: IPTORRENTS_HOST or 127.0.0.1).")
@click.option(
    "--port", type=int, default=None, help="Bind port (default: IPTORRENTS_PORT or 8765)."
)
@click.option("--path", default=None, help="Endpoint path (default: IPTORRENTS_PATH or /mcp).")
@click.option(
    "--transport",
    type=click.Choice(["http", "streamable-http", "stdio", "sse"]),
    default="http",
    show_default=True,
    help="MCP transport; http is FastMCP's streamable HTTP transport.",
)
@click.pass_context
def serve(
    ctx: click.Context, host: str | None, port: int | None, path: str | None, transport: str
) -> None:
    """Run the MCP server over streamable HTTP (default http://127.0.0.1:8765/mcp)."""
    settings: Settings = ctx.obj["settings"]
    updates: dict[str, object] = {}
    if host is not None:
        updates["host"] = host
    if port is not None:
        updates["port"] = port
    if path is not None:
        updates["path"] = path
    if updates:
        settings = settings.model_copy(update=updates)
    if transport != "stdio":
        click.echo(
            f"Serving iptorrents MCP ({settings.source} source) on http://{settings.host}:{settings.port}{settings.path}",
            err=True,
        )
    try:
        run_server(settings, transport=transport)  # type: ignore[arg-type]
    except KeyboardInterrupt:
        pass
    except IptorrentsError as exc:
        _fail(ctx, exc)


@main.command()
@click.argument("query")
@click.option(
    "-c",
    "--category",
    default=None,
    help="Category id (e.g. 72) or category name filter (e.g. Movies).",
)
@click.option("--freeleech", is_flag=True, help="Only return freeleech torrents.")
@click.option(
    "--sort",
    "sort_",
    default="seeders",
    show_default=True,
    type=click.Choice(SORT_CHOICES, case_sensitive=False),
    help="Result ordering.",
)
@click.option(
    "--limit", default=25, show_default=True, type=click.IntRange(1, 100), help="Maximum results."
)
@click.option("--json", "as_json", is_flag=True, help="Print the SearchResult as JSON.")
@click.pass_context
def search(
    ctx: click.Context,
    query: str,
    category: str | None,
    freeleech: bool,
    sort_: str,
    limit: int,
    as_json: bool,
) -> None:
    """Search IPTorrents for QUERY."""
    settings: Settings = ctx.obj["settings"]
    try:
        parsed = SearchQuery(
            query=query, category=category, freeleech_only=freeleech, sort=sort_, limit=limit
        )
    except ValidationError as exc:
        first = exc.errors()[0]
        raise click.BadParameter(first.get("msg", "invalid value"), param_hint="QUERY") from exc

    async def run() -> SearchResult:
        async with build_source(settings) as source:
            results = await source.search(
                parsed.query,
                category=parsed.category,
                freeleech_only=parsed.freeleech_only,
                sort=parsed.sort,
                limit=parsed.limit,
            )
        return SearchResult(query=parsed, results=results, count=len(results))

    try:
        result = asyncio.run(run())
    except IptorrentsError as exc:
        _fail(ctx, exc)
        return
    if as_json:
        click.echo(result.model_dump_json(indent=2))
    else:
        click.echo(_format_search_result(result))


@main.command("get")
@click.argument("torrent_id", type=int)
@click.option("--json", "as_json", is_flag=True, help="Print the TorrentDetail as JSON.")
@click.pass_context
def get_cmd(ctx: click.Context, torrent_id: int, as_json: bool) -> None:
    """Show full details for one torrent by TORRENT_ID."""
    settings: Settings = ctx.obj["settings"]

    async def run() -> TorrentDetail:
        async with build_source(settings) as source:
            return await source.get_torrent(torrent_id)

    try:
        detail = asyncio.run(run())
    except IptorrentsError as exc:
        _fail(ctx, exc)
        return
    if as_json:
        click.echo(detail.model_dump_json(indent=2))
    else:
        click.echo(_format_torrent_detail(detail))


@main.command()
@click.argument("torrent_id", type=int)
@click.option(
    "-o",
    "--output",
    type=click.Path(path_type=Path),
    default=None,
    help="Output file, or directory to save into (default: ./<filename>).",
)
@click.pass_context
def download(ctx: click.Context, torrent_id: int, output: Path | None) -> None:
    """Download the .torrent file for TORRENT_ID."""
    settings: Settings = ctx.obj["settings"]

    async def run() -> tuple[bytes, str]:
        async with build_source(settings) as source:
            payload = await source.download_torrent(torrent_id)
        return payload.content, payload.filename

    try:
        content, filename = asyncio.run(run())
    except IptorrentsError as exc:
        _fail(ctx, exc)
        return

    if output is None:
        destination = Path(filename)
    elif output.is_dir() or str(output).endswith("/"):
        destination = output / filename
    else:
        destination = output
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
    except OSError as exc:
        click.echo(f"Error: could not write {destination}: {exc}", err=True)
        ctx.exit(1)
    click.echo(f"Saved {len(content)} bytes to {destination}")


if __name__ == "__main__":
    main()
