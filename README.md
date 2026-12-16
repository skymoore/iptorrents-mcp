# iptorrents-mcp

A clean-room **IPTorrents MCP server** (FastMCP over streamable HTTP) and **Click CLI** for searching
torrents, fetching torrent details and downloading `.torrent` files from
[iptorrents.com](https://iptorrents.com).

- Two interchangeable backends behind one async interface: an **RSS/passkey feed** source
  (default) and an **HTML scraper** source (cookie auth).
- Three MCP tools: `search_torrents`, `get_torrent`, `download_torrent`.
- `iptorrents` CLI with `serve`, `search`, `get` and `download`.
- pydantic v2 models, typed errors, modern `lxml` parsing (no BeautifulSoup), async `httpx`.
- Fully offline test suite (saved HTML/RSS fixtures + mocked HTTP transport).

## Install from PyPI

```bash
uvx --from iptorrents-mcp iptorrents --help      # or: uv tool install iptorrents-mcp
```

MCP client config (stdio):

```json
{
  "mcpServers": {
    "iptorrents": {
      "command": "uvx",
      "args": ["--from", "iptorrents-mcp", "iptorrents", "serve", "--transport", "stdio"],
      "env": { "IPTORRENTS_SOURCE": "rss", "IPTORRENTS_PASSKEY": "…", "IPTORRENTS_UID": "…" }
    }
  }
}
```

## Quick start (uv)

Requires Python >= 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync                       # creates .venv and installs pinned dependencies from uv.lock
cp .env.example .env          # then fill in IPTORRENTS_PASSKEY (RSS) and/or IPTORRENTS_UID + IPTORRENTS_PASS (HTML)

uv run iptorrents --help
uv run iptorrents search "ubuntu 24.04" --limit 5
```

The package is installed in editable mode by `uv sync`; `uv run iptorrents ...` and
`uv run python -m iptorrents_mcp.cli ...` both work.

## Configuration

All settings come from environment variables prefixed with `IPTORRENTS_` (or a `.env` file loaded
with python-dotenv; pass `--env-file PATH` before the subcommand to use another file).

| Variable | Default | Meaning |
| --- | --- | --- |
| `IPTORRENTS_SOURCE` | `rss` | Backend: `rss` (passkey feed) or `html` (cookie scraper) |
| `IPTORRENTS_PASSKEY` | – | RSS feed passkey (`tp`), required for the `rss` source |
| `IPTORRENTS_UID` | – | Numeric user id; sent as the RSS `u=` segment and as the `uid` cookie for HTML/detail pages |
| `IPTORRENTS_PASS` | – | `pass` cookie for the `html` source (and `get_torrent` with the `rss` source) |
| `IPTORRENTS_CF_CLEARANCE` | – | Optional `cf_clearance` cookie for Cloudflare-protected HTML requests |
| `IPTORRENTS_HOST` | `127.0.0.1` | Bind host for the MCP HTTP server |
| `IPTORRENTS_PORT` | `8765` | Bind port |
| `IPTORRENTS_PATH` | `/mcp` | Endpoint path for the MCP HTTP server |
| `IPTORRENTS_BASE_URL` | `https://iptorrents.com` | Site base URL (override for a mirror/proxy) |
| `IPTORRENTS_TIMEOUT` | `30` | HTTP timeout in seconds |
| `IPTORRENTS_USER_AGENT` | Firefox UA | User-Agent header (extra, optional) |

Secrets are marked `repr=False`, so printing `Settings` never leaks them.

## Data sources

`TorrentSource` (in [`src/iptorrents_mcp/sources/base.py`](src/iptorrents_mcp/sources/base.py)) is the
only thing the tools and CLI depend on. Two implementations ship in the box, selected with
`IPTORRENTS_SOURCE`.

### `rss` — `IptorrentsRssSource` (default)

Uses the site's XML/RSS feed (no cookies needed; the passkey is the credential):

```
GET https://iptorrents.com/t.rss?u=<uid>;tp=<passkey>;<category ids...>;q=<query>
```

- Up to 100 `<item>`s, newest first. Each item's `<title>`, `<link>` (`/t/<id>`), `<pubDate>`
  (RFC-822), `<description>` (`"17.3 GB; Movie/4K (S:73 L:1)"` → human size, category,
  seeders/leechers) and `<enclosure url="...download.php/<id>/<name>.torrent?torrent_pass=<tp>"
  length="<bytes>">` are parsed.
- A wrong/expired passkey answers HTTP 404 → raised as `AuthError`.
- The feed has **no sort parameter**: results are sorted client-side for every `sort` value
  (`relevance` keeps the feed order, i.e. newest first).
- `freeleech_only` and non-numeric category filters are applied client-side; numeric category ids
  (e.g. `--category 48` or `48,101`) are inserted into the feed URL as `;<id>` segments.
- `get_torrent(id)` has no feed equivalent, so it fetches the HTML detail page `/t/<id>/` using
  `IPTORRENTS_UID` + `IPTORRENTS_PASS` cookies; without them it raises `AuthError`.
- `download_torrent(id)` requests `download.php/<id>/<id>.torrent?torrent_pass=<tp>`. (The enclosure
  URL in the feed uses the torrent's slug as the filename segment; the `<id>.torrent` form matches
  the site's fallback download path and is used here because a bare id has no slug.)
- Feeleech is detected only when the feed description mentions `Freeleech`.

### `html` — `IPTorrentsHtmlSource`

Scrapes the classic cookie-authenticated pages using `uid`, `pass` and optional `cf_clearance`
cookies.

- `GET /t?q=<query>&qf=&o=<sort>&cat=<numeric id>` — `o` maps: `seeders→seeders`,
  `leechers→leechers`, `size→size`, `downloads→completed`, `name→name`, `age→age`; `relevance`
  omits `o`.
- The parser ([`parsing.py`](src/iptorrents_mcp/sources/parsing.py)) reads `table#torrents`, maps
  columns by their **header labels** (`Type`, `Name`, `Added`, `Size`, `S`, `L`, `C`, `FL`, …) and
  falls back to positional heuristics (category = first cell with an `<img>`, name = the `/t/<id>`
  anchor, size = the first non-claimed size-like cell, counts = the trailing integer cells from
  the right). No fragile `cols[-4]` indexing.
- Text is read per cell and whitespace-normalised, so size/counts never run together and the
  "Added" timestamp is parsed from the `Added` column or the name cell's `.sub` block into an
  aware UTC `datetime` (`added_raw` keeps the original text).
- Freeleech is detected from row/span classes (`fl`, `freeleech`), `title`/`alt`/`src` attributes
  and badge text (e.g. `Freeleech`, `FL`, `Free` inside `span.fl`) — never from the torrent name.
- Not-logged-in is detected properly: `401/403`, a redirect whose final path contains `/login`
  (or `/signin`), or a page without `table#torrents` that has a login form (password input in a
  login-ish form) or a login title with register/password hints. The word "sign in" elsewhere on a
  results page does not trigger it.
- `get_torrent(id)` reads `/t/<id>/` (same row parser, must contain the requested id) and adds
  `info_hash` (when an "Info Hash" cell/label or `*hash*` element is present) and `description`
  (when a description-like element is present).
- `download_torrent(id)` reads `download.php/<id>/<id>.torrent`, rejects HTML responses
  (`AuthError` for a login page, `ParseError` otherwise) and takes the filename from
  `Content-Disposition` (falling back to `<id>.torrent`).

## Running the MCP server (streamable HTTP)

```bash
uv run iptorrents serve
# Serving iptorrents MCP (rss source) on http://127.0.0.1:8765/mcp
```

`serve` runs FastMCP's **streamable HTTP** transport (`transport="http"`, the streamable-http
transport in FastMCP) on `IPTORRENTS_HOST:IPTORRENTS_PORT` at `IPTORRENTS_PATH` (default
`http://127.0.0.1:8765/mcp`). Override with `--host`, `--port`, `--path`, or choose
`--transport streamable-http|http|sse|stdio`.

Quick liveness check (a bare GET returns 406/400 from the MCP endpoint, which is enough):

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8765/mcp
```

### Pointing theuth (or any MCP client) at it

Start the server (for example as a background job) and register the URL as a remote MCP server.
For theuth, a file such as `~/.theuth/mcp/iptorrents-mcp.json`:

```json
{
  "iptorrents": {
    "url": "http://127.0.0.1:8765/mcp"
  }
}
```

The tools then appear as `search_torrents`, `get_torrent` and `download_torrent` (prefix/collision
rules may rename them to `<server>__<tool>`).

### MCP tools

| Tool | Arguments | Returns |
| --- | --- | --- |
| `search_torrents` | `query` (required), `category` (numeric id or name filter), `freeleech_only` (bool), `sort` (`seeders` default, `leechers`, `size`, `downloads`/`completed`, `name`, `age`, `relevance`), `limit` (1–100, default 25) | `SearchResult` JSON: `{query, results: [Torrent…], count}` |
| `get_torrent` | `torrent_id` (int) | `TorrentDetail` JSON: Torrent fields + `info_hash`, `description` |
| `download_torrent` | `torrent_id` (int) | `DownloadResult` JSON: `{torrent_id, filename, size_bytes, content_type: "application/x-bittorrent", encoding: "base64", content_base64}` |

`Torrent` fields: `id`, `name`, `category`, `size` (human string), `size_bytes` (int or null),
`seeders`, `leechers`, `downloads`, `added` (UTC datetime or null), `added_raw`, `freeleech`,
`download_url`, `details_url`.

**`download_torrent` return convention:** MCP responses are JSON, so the `.torrent` bytes are
returned inline as **base64** in `content_base64`. The caller writes it out with
`base64.b64decode(content_base64)` to a file named `filename`; the result is a standard BEP-3
bencoded `.torrent` file. (The CLI's `download` command writes the decoded bytes straight to
disk.)

Errors from the source are raised as MCP `ToolError`s prefixed with the typed error name, e.g.
`AuthError: Missing IPTORRENTS_PASSKEY ...`, `NotFoundError: ...`, `RateLimitError: ...`.

## CLI

```bash
uv run iptorrents serve [--host H] [--port P] [--path /mcp] [--transport http|streamable-http|stdio|sse]

uv run iptorrents search QUERY [--category ID_OR_NAME] [--freeleech] \
    [--sort relevance|seeders|leechers|size|downloads|completed|name|age] \
    [--limit N] [--json]

uv run iptorrents get TORRENT_ID [--json]

uv run iptorrents download TORRENT_ID [-o FILE_OR_DIR]
```

Examples:

```bash
uv run iptorrents search "The Office S01" --limit 5
uv run iptorrents search "ubuntu" --freeleech --sort seeders --json | jq '.results[0]'
uv run iptorrents search "matrix" --category 72 --sort downloads
uv run iptorrents get 12345 --json
uv run iptorrents download 12345 -o ~/Downloads/
```

Human `search` output is a table (`ID  S/L  SIZE  CATEGORY  ADDED  NAME`, `[FL]` marks freeleech);
`--json` prints the `SearchResult` JSON. `download` writes to `./<remote filename>` by default, or
to `-o FILE` / into `-o DIR/`.

Exit codes: `0` success, `2` bad CLI usage **or** auth error (`AuthError`: missing/rejected
credentials, login wall), `3` not found (`NotFoundError`), `4` rate limited (`RateLimitError`),
`5` parse error (`ParseError`), `6` upstream/network error (`UpstreamError`), `1` other errors.

## Architecture

```
iptorrents-mcp/
├── pyproject.toml / uv.lock
├── .env.example
├── src/iptorrents_mcp/
│   ├── config.py        Settings (pydantic-settings, prefix IPTORRENTS_, .env via python-dotenv)
│   ├── errors.py        IptorrentsError, AuthError, ParseError, NotFoundError, RateLimitError, UpstreamError
│   ├── models.py        SortField, Torrent, TorrentDetail, SearchQuery, SearchResult, TorrentDownload, DownloadResult
│   ├── sources/
│   │   ├── base.py            TorrentSource ABC + sort_torrents helper
│   │   ├── parsing.py         pure HTML + RSS parsers and size/date/text helpers
│   │   ├── http.py            shared AsyncClient builder, status→error mapping, filename parsing
│   │   ├── iptorrents_rss.py  IptorrentsRssSource (passkey feed)
│   │   ├── iptorrents_html.py IPTorrentsHtmlSource (cookie scraper)
│   │   └── factory.py         create_source(settings) -> TorrentSource
│   ├── tools.py         TorrentTools (3 MCP tools) + register_tools(mcp, tools)
│   ├── server.py        create_server(source=...) / run_server(settings) — FastMCP streamable HTTP
│   └── cli.py           Click CLI (serve / search / get / download)
└── tests/               fixtures/ (HTML + RSS) and offline pytest modules
```

### The data-source interface

```python
class TorrentSource(ABC):
    async def search(self, query: str, *, category: str | None = None,
                     freeleech_only: bool = False,
                     sort: SortField | str = SortField.SEEDERS,
                     limit: int = 25) -> list[Torrent]: ...
    async def get_torrent(self, torrent_id: int) -> TorrentDetail: ...
    async def download_torrent(self, torrent_id: int) -> TorrentDownload: ...
    async def aclose(self) -> None: ...
    async def __aenter__(self) -> TorrentSource: ...
    async def __aexit__(...) -> None: ...
```

- `TorrentTools(source)` and the CLI's `build_source(settings)` receive the source by dependency
  injection; `create_server(source=fake)` injects any implementation (used by the tests).
- Implementations are fully async, share one `httpx.AsyncClient` (timeouts + `follow_redirects`)
  created lazily and closed by `aclose()` — the server's FastMCP lifespan closes the source on
  shutdown. No blocking I/O runs inside coroutines.
- Every failure is one of the typed errors above (transport/timeout → `UpstreamError`), never a
  bare `Exception`.

### Adding another backend

1. Create `src/iptorrents_mcp/sources/<name>.py` with a class implementing `TorrentSource`
   (use `sources/parsing.py` for pure parsing logic and `sources/http.py` for the shared client
   helpers).
2. Add it to `create_source()` in `sources/factory.py` (and extend the `source` `Literal` in
   `config.py`).
3. Write parser tests against a saved fixture and source tests with `httpx.MockTransport` — no
   network needed. The MCP tools and the CLI pick it up automatically.

### Error types

| Error | When |
| --- | --- |
| `AuthError` | Missing/rejected credentials, login redirect, login form page, RSS 404 (bad passkey) |
| `NotFoundError` | HTTP 404, no matching row on a detail page, invalid id |
| `RateLimitError` | HTTP 429 |
| `ParseError` | Missing torrents table, unexpected rows, malformed XML/HTML, HTML instead of a `.torrent` |
| `UpstreamError` | Timeouts, network errors, unexpected HTTP statuses (5xx etc.) |

## Tests

```bash
uv run pytest            # 235 tests, offline (no network, no credentials needed)
uv run black --check .   # formatting check
uv run black .           # reformat
```

Fixtures in `tests/fixtures/`: `search_results.html` (header-mapped table with badges, commas in
counts, nested spans, a name containing "Freeleech", a missing download anchor), 
`search_results_no_header.html` (positional heuristic fallback), `login_page.html`, `no_table.html`,
`empty_results.html`, `garbage_table.html`, `torrent_detail.html`, `feed.xml` (RSS with enclosure,
comma seeder counts, Freeleech marker, missing enclosure and a broken item).

Test modules: `test_models.py`, `test_config.py`, `test_parsing_html.py`, `test_parsing_rss.py`,
`test_sources_html.py`, `test_sources_rss.py` (all via `httpx.MockTransport`), `test_tools.py`
(injected fake `TorrentSource` plus a real FastMCP `Client` round-trip) and `test_cli.py` (Click
`CliRunner` with the fake source).

## Caveats and assumptions

- **Clean-room selectors.** The HTML parser is written from the reference scraper's observed
  selectors (`table#torrents`, `/t/<id>` links, category `<img alt>`, `download.php` anchors,
  `.sub` blocks) plus header-driven column mapping and heuristics; the layout was not re-verified
  against live IPTorrents pages in this environment (no live requests were made). If the site
  changes its markup, the parser fails loudly with `ParseError` rather than returning garbage,
  and the selectors are isolated in `sources/parsing.py`.
- **Numeric category filter** for the HTML source sends `cat=<id>` (and RSS puts `;<id>` in the
  feed URL). Category *names* are always filtered client-side after fetching, so a page of
  results may contain fewer than `limit` matches.
- **`freeleech_only`** is a client-side filter for both backends (the freeleech flag comes from
  badges/attributes in HTML, and only from the word "Freeleech" in an RSS description).
- **RSS sort** is client-side (the feed is newest-first); `downloads` has no RSS data (always 0),
  so sorting by it keeps input order. `limit` is applied after filtering/sorting; the feed holds
  up to 100 items and there is no pagination.
- **RSS `get_torrent`** needs HTML cookies (`IPTORRENTS_UID`, `IPTORRENTS_PASS`); **RSS
  `download_torrent`** constructs `download.php/<id>/<id>.torrent?torrent_pass=<tp>` (the feed's
  own enclosure URLs are passed through unchanged when present in search results).
- **Timestamps**: HTML dates without a zone are treated as UTC; RSS RFC-822 dates are converted to
  UTC. Relative text such as "3 hours ago" yields `added = null` (with `added_raw` kept).
- **Sizes** use binary multiples (1 KB = 1024 B) to match how tracker sizes are displayed;
  `size_bytes` is `null` when the size text is not parseable.
- A bare GET to `/mcp` is expected to answer 406/400 (MCP requires an `Accept` header naming
  `text/event-stream` / `application/json`); that still confirms the server is listening.
