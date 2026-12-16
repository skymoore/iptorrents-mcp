<div align="center">

# iptorrents-mcp

**Search, inspect and download torrents from [IPTorrents](https://iptorrents.com) — from your AI agent or your terminal.**

A Model Context Protocol server (FastMCP) and a Click CLI, sharing one async, typed, fully-tested core.

[![PyPI](https://img.shields.io/pypi/v/iptorrents-mcp?color=2563eb&logo=pypi&logoColor=white)](https://pypi.org/project/iptorrents-mcp/)
[![Python](https://img.shields.io/pypi/pyversions/iptorrents-mcp?logo=python&logoColor=white)](https://pypi.org/project/iptorrents-mcp/)
[![License: MIT](https://img.shields.io/badge/license-MIT-16a34a.svg)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-235%20offline-16a34a.svg)](#development)
[![MCP](https://img.shields.io/badge/MCP-streamable%20HTTP%20%2B%20stdio-7c3aed.svg)](https://modelcontextprotocol.io)

</div>

---

## Why

- **Two backends, one interface.** An **RSS/passkey feed** source (default, cookieless) and an **HTML scraper** source (cookie auth for full search and detail pages). Both sit behind the same `TorrentSource` ABC.
- **Three MCP tools.** `search_torrents`, `get_torrent`, `download_torrent` — typed JSON in, typed JSON out.
- **A real CLI.** `serve`, `search`, `get`, `download` — human tables or `--json`, with meaningful exit codes.
- **Typed everything.** pydantic v2 models, `AuthError` / `NotFoundError` / `RateLimitError` / `ParseError` / `UpstreamError`, async `httpx`, modern `lxml` parsing (no BeautifulSoup).
- **Offline tests.** 235 tests over saved HTML/RSS fixtures and `httpx.MockTransport` — no network, no credentials.

## Install

```bash
# zero-install, run straight from PyPI
uvx --from iptorrents-mcp iptorrents --help

# or install it as a persistent tool (faster cold start, see FAQ)
uv tool install iptorrents-mcp
```

Requires Python ≥ 3.12 and [uv](https://docs.astral.sh/uv/).

### Use as an MCP server

**Any MCP client (stdio):**

```json
{
  "mcpServers": {
    "iptorrents": {
      "command": "uvx",
      "args": ["--from", "iptorrents-mcp", "iptorrents", "serve", "--transport", "stdio"],
      "env": {
        "IPTORRENTS_SOURCE": "rss",
        "IPTORRENTS_PASSKEY": "<your passkey>",
        "IPTORRENTS_UID": "<your numeric user id>",
        "IPTORRENTS_PASS": "<your pass cookie, for details>"
      }
    }
  }
}
```

**Streamable HTTP:**

```bash
iptorrents serve            # http://127.0.0.1:8765/mcp
```

```json
{ "mcpServers": { "iptorrents": { "url": "http://127.0.0.1:8765/mcp" } } }
```

Your RSS passkey is the `tp=` value inside the torrent-feed URL on your IPT profile page; the numeric `u=` in the same URL is your `IPTORRENTS_UID`.

## Quick start (from source)

```bash
git clone https://github.com/skymoore/iptorrents-mcp.git && cd iptorrents-mcp
uv sync
cp .env.example .env        # fill in IPTORRENTS_PASSKEY (and UID/PASS for details)

uv run iptorrents search "ubuntu 24.04" --limit 5
uv run iptorrents search "dune" --freeleech --sort seeders
uv run iptorrents get 12345 --json
uv run iptorrents download 12345 -o ~/Downloads/
```

## Configuration

Everything is an environment variable prefixed `IPTORRENTS_`, optionally loaded from `.env` (python-dotenv). Secrets are `repr=False`, so logging `Settings` never leaks them.

| Variable | Default | Purpose |
| --- | --- | --- |
| `IPTORRENTS_SOURCE` | `rss` | Backend: `rss` (passkey feed) or `html` (cookie scraper) |
| `IPTORRENTS_PASSKEY` | — | RSS feed passkey (`tp`); required for `rss` |
| `IPTORRENTS_UID` | — | Numeric user id; RSS `u=` segment and `uid` cookie |
| `IPTORRENTS_PASS` | — | `pass` cookie; required for `html` and for `get_torrent` under `rss` |
| `IPTORRENTS_CF_CLEARANCE` | — | Optional `cf_clearance` cookie for Cloudflare-protected pages |
| `IPTORRENTS_HOST` / `PORT` / `PATH` | `127.0.0.1` / `8765` / `/mcp` | HTTP server bind |
| `IPTORRENTS_BASE_URL` | `https://iptorrents.com` | Site base URL (mirror/proxy) |
| `IPTORRENTS_TIMEOUT` | `30` | HTTP timeout (seconds) |
| `IPTORRENTS_USER_AGENT` | Firefox UA | Request User-Agent |

## MCP tools

| Tool | Arguments | Returns |
| --- | --- | --- |
| `search_torrents` | `query` *(required)*, `category` *(id or name)*, `freeleech_only`, `sort` (`seeders` default, `leechers`, `size`, `downloads`/`completed`, `name`, `age`, `relevance`), `limit` (1–100, default 25) | `SearchResult`: `{query, results: [Torrent], count}` |
| `get_torrent` | `torrent_id` | `TorrentDetail`: torrent fields + `info_hash`, `description` |
| `download_torrent` | `torrent_id` | `DownloadResult`: `{torrent_id, filename, size_bytes, content_type, encoding: "base64", content_base64}` |

**`Torrent` fields:** `id`, `name`, `category`, `size`, `size_bytes`, `seeders`, `leechers`, `downloads`, `added`, `added_raw`, `freeleech`, `download_url`, `details_url`.

`download_torrent` returns the `.torrent` bytes inline as base64 (MCP responses are JSON); write `base64.b64decode(content_base64)` to `filename` to get a standard BEP-3 file. Errors surface as `ToolError`s prefixed with the typed error name (e.g. `AuthError: Missing IPTORRENTS_PASSKEY`).

## CLI

```text
iptorrents serve    [--host H] [--port P] [--path /mcp] [--transport http|streamable-http|stdio|sse]
iptorrents search   QUERY [--category ID_OR_NAME] [--freeleech] [--sort SORT] [--limit N] [--json]
iptorrents get      TORRENT_ID [--json]
iptorrents download TORRENT_ID [-o FILE_OR_DIR]
```

Human `search` prints a table (`ID  S/L  SIZE  CATEGORY  ADDED  NAME`, `[FL]` for freeleech); `--json` prints the full `SearchResult`. `download` writes to `./<remote filename>` unless `-o` names a file or directory.

**Exit codes:** `0` ok · `2` usage or auth error · `3` not found · `4` rate limited · `5` parse error · `6` upstream/network error · `1` other.

## How it works

```mermaid
flowchart LR
    CLI["Click CLI<br/>serve · search · get · download"] --> Tools["TorrentTools<br/>(3 MCP tools)"]
    MCP["FastMCP server<br/>streamable HTTP / stdio"] --> Tools
    Tools --> ABC["TorrentSource<br/>async interface"]
    CLI --> ABC
    ABC --> RSS["IptorrentsRssSource<br/>passkey feed · cookieless"]
    ABC --> HTML["IPTorrentsHtmlSource<br/>uid/pass cookies · table#torrents parser"]
    RSS --> Site[("iptorrents.com")]
    HTML --> Site
```

### Backends

Both implement:

```python
class TorrentSource(ABC):
    async def search(self, query: str, *, category: str | None = None,
                     freeleech_only: bool = False,
                     sort: SortField | str = SortField.SEEDERS,
                     limit: int = 25) -> list[Torrent]: ...
    async def get_torrent(self, torrent_id: int) -> TorrentDetail: ...
    async def download_torrent(self, torrent_id: int) -> TorrentDownload: ...
    async def aclose(self) -> None: ...
```

They share one lazily created `httpx.AsyncClient` (timeouts, redirects), closed by `aclose()`; the server's FastMCP lifespan closes it on shutdown. Every failure is a typed error — never a bare `Exception`.

<table>
<tr><th></th><th><code>rss</code> — default</th><th><code>html</code></th></tr>
<tr><td><b>Auth</b></td><td>passkey in the feed URL</td><td><code>uid</code> + <code>pass</code> (+ optional <code>cf_clearance</code>) cookies</td></tr>
<tr><td><b>Search</b></td><td><code>GET /t.rss?u=…;tp=…;cat;q=</code>, up to 100 items, newest first</td><td><code>GET /t?q=…&amp;o=&lt;sort&gt;&amp;cat=&lt;id&gt;</code></td></tr>
<tr><td><b>Sorting</b></td><td>client-side (feed has no sort param)</td><td>server-side via <code>o=</code></td></tr>
<tr><td><b>Details</b></td><td><code>/t/&lt;id&gt;/</code> via cookies — needs UID/PASS</td><td><code>/t/&lt;id&gt;/</code></td></tr>
<tr><td><b>Download</b></td><td><code>download.php/&lt;id&gt;/&lt;id&gt;.torrent?torrent_pass=…</code></td><td><code>download.php/&lt;id&gt;/&lt;id&gt;.torrent</code> with cookies</td></tr>
<tr><td><b>Freeleech</b></td><td>word “Freeleech” in the item description only</td><td>row/span classes, badge titles and icons (never the name)</td></tr>
<tr><td><b>Bad credentials</b></td><td>HTTP 404 → <code>AuthError</code></td><td>login redirect, 401/403, or a login form → <code>AuthError</code></td></tr>
</table>

The HTML parser maps columns by their **header labels** (`Type`, `Name`, `Added`, `Size`, `S`, `L`, `C`, `FL`, …) and falls back to positional heuristics; sizes, counts and the "Added" timestamp are read per cell and normalised. Selectors live in one place: `sources/parsing.py`.

### Errors

| Error | When |
| --- | --- |
| `AuthError` | Missing/rejected credentials, login wall, RSS 404 (bad passkey) |
| `NotFoundError` | HTTP 404, no matching row, invalid id |
| `RateLimitError` | HTTP 429 |
| `ParseError` | Missing torrents table, malformed XML/HTML, HTML instead of a `.torrent` |
| `UpstreamError` | Timeouts, network errors, unexpected 5xx |

## Development

```bash
uv run pytest            # 235 tests, fully offline
uv run black --check .   # formatting (line length 100)
```

```text
src/iptorrents_mcp/
├── config.py     Settings (pydantic-settings, prefix IPTORRENTS_)
├── errors.py     typed error hierarchy
├── models.py     SortField, Torrent, TorrentDetail, SearchQuery, SearchResult, …
├── sources/      base.py · parsing.py · http.py · iptorrents_rss.py · iptorrents_html.py · factory.py
├── tools.py      TorrentTools + register_tools(mcp, tools)
├── server.py     create_server(source=…) / run_server(settings)
└── cli.py        Click CLI
tests/            fixtures/ (HTML + RSS) + offline pytest modules
```

**Adding a backend:** implement `TorrentSource` in `sources/<name>.py`, register it in `sources/factory.py` (and the `source` literal in `config.py`), add fixture-based tests. The MCP tools and CLI pick it up automatically.

## FAQ

**Why is the first `uvx` run slow?** `uvx --from iptorrents-mcp` builds an ephemeral environment for the package and its dependency tree — 65 distributions (FastMCP drags in `mcp`, `starlette`, `uvicorn`, `anyio`, `pydantic`, `httpx`, `lxml`, …). The first run resolves and downloads all of them; later runs reuse uv's cache and start in about half a second. If you want every start to be fast, install it once with `uv tool install iptorrents-mcp` and point your MCP client at the installed `iptorrents` binary.

## Caveats

- **Clean-room selectors** were verified against saved fixtures, not live pages. If IPT changes markup the parser raises `ParseError` instead of returning garbage.
- Category **names** and `freeleech_only` are filtered client-side for both backends (so a result page may hold fewer than `limit` matches). Numeric categories are sent to the server.
- RSS sorting is client-side; `downloads` is always `0` from RSS, so sorting by it keeps feed order. The feed has no pagination.
- Timestamps without a zone are treated as UTC; relative text ("3 hours ago") yields `added = null` with `added_raw` kept. Sizes use binary multiples (1 KB = 1024 B).
- A bare GET to `/mcp` answers 406/400 — that is the MCP endpoint asking for an `Accept` header, not an error.

## License

MIT — see [LICENSE](LICENSE).
