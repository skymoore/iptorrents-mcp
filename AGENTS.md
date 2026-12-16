# AGENTS.md — working on iptorrents-mcp

Instructions for coding agents (and humans) who need to set up, run, or change this repository.

## What this repo is

A Python package with two front ends over one async core:

- **MCP server** (FastMCP): `search_torrents`, `get_torrent`, `download_torrent`
- **Click CLI**: `iptorrents serve | search | get | download`

Two interchangeable backends live behind `TorrentSource` (`src/iptorrents_mcp/sources/`):

| Backend | Auth | Use for |
| --- | --- | --- |
| `rss` (default) | RSS passkey (`IPTORRENTS_PASSKEY`) + `IPTORRENTS_UID` | searching through the passkey feed; cookieless, no Cloudflare |
| `html` | cookies `uid` + `pass` (+ optional `cf_clearance`) | full search, sorting, details, works when the feed is limited |

`get_torrent` under `rss` still hits the HTML detail page, so it also needs the `uid`/`pass` cookies. Without them the tool fails with `AuthError`.

## Credentials — where to get them

All credentials are environment variables (prefix `IPTORRENTS_`), loaded from the process environment or a local `.env` file. Copy `.env.example` to `.env` and fill it in. **Never commit `.env`** (already in `.gitignore`) and never print credential values — `Settings` marks them `repr=False` for that reason.

### `IPTORRENTS_PASSKEY` (the RSS passkey, `tp`)

1. Sign in at <https://iptorrents.com>.
2. Open the RSS feed URL. On the profile / "Get RSS" page (`https://iptorrents.com/getrss.php`, linked from Settings) the site shows a feed URL like:

   ```text
   https://iptorrents.com/t.rss?u=<numeric uid>;tp=<passkey>;...
   ```

3. The value after `tp=` is `IPTORRENTS_PASSKEY`. It is unique per account and does not expire on its own.

### `IPTORRENTS_UID` (numeric user id)

The value after `u=` in the same feed URL. It is also the `uid` cookie value on iptorrents.com. Required for the RSS feed's `u=` segment and for every HTML request.

### `IPTORRENTS_PASS` (the `pass` cookie)

The HTML (detail pages, login session) requires the `pass` cookie from a signed-in browser:

1. Sign in to <https://iptorrents.com> in a browser.
2. Open DevTools → Application (or Storage) → Cookies → `https://iptorrents.com`.
3. Copy the value of the cookie named `pass`.
4. Put it in `.env` as `IPTORRENTS_PASS=...` (or export it in the environment).

If the cookie is expired or the HTML pages redirect to login, the client raises `AuthError`.

### `IPTORRENTS_CF_CLEARANCE` (optional)

Only needed if Cloudflare starts challenging requests on the HTML source. Copy the `cf_clearance` cookie from a signed-in browser the same way. Leave empty otherwise.

### Where the owner keeps these (this machine, theuth harness)

- Vault secrets (readable by the harness, never printed): `iptorrents.passkey`, `iptorrents.uid`, `iptorrents.pass`
- MCP server registration: `~/.theuth/mcp/iptorrents.json` (stdio transport; `IPTORRENTS_PASSKEY` is a `f6c452ecfae766ccf30ee365ca94983d` placeholder)
- Repo checkout: `~/Develop/skymoore/iptorrents-mcp` — run from the repo `.venv` (`uv run iptorrents ...`) to skip the `uvx` cold-start cost.

## Setup from source

```bash
git clone https://github.com/skymoore/iptorrents-mcp.git
cd iptorrents-mcp
uv sync                       # creates .venv and installs deps
cp .env.example .env          # fill in passkey/uid (and pass for details)
```

Smoke-test without an MCP client:

```bash
uv run iptorrents search "ubuntu 24.04" --limit 5
uv run iptorrents search "dune" --freeleech --sort seeders
uv run iptorrents get 12345 --json
uv run iptorrents download 12345 -o ~/Downloads/
```

Verify the stdio MCP handshake (no network needed):

```bash
printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"check","version":"0"}}}' \
  | uv run iptorrents serve --transport stdio 2>/dev/null | head -1
```

## Register as an MCP server

**stdio (any MCP client):**

```json
{
  "mcpServers": {
    "iptorrents": {
      "command": "uvx",
      "args": ["--from", "iptorrents-mcp", "iptorrents", "serve", "--transport", "stdio"],
      "env": {
        "IPTORRENTS_SOURCE": "rss",
        "IPTORRENTS_PASSKEY": "<passkey>",
        "IPTORRENTS_UID": "<uid>",
        "IPTORRENTS_PASS": "<pass cookie>"
      }
    }
  }
}
```

**Streamable HTTP:** run `iptorrents serve` (binds `http://127.0.0.1:8765/mcp`) and point the client at that URL. A bare GET returns 406/400 — that is normal for the MCP endpoint (it wants an `Accept` header).

Prefer the repo `.venv/bin/iptorrents` over `uvx` in a local config: it skips uv's per-run environment resolution.

## Development rules

```bash
uv run pytest            # 235 tests, fully offline (fixtures + httpx.MockTransport)
uv run black --check .   # formatting, line length 100
```

- Python ≥ 3.12, `uv` for everything, `pydantic` v2 models, `httpx` async client, `lxml` (no BeautifulSoup), FastMCP, Click.
- Every failure path raises a typed error from `errors.py` (`AuthError`, `NotFoundError`, `RateLimitError`, `ParseError`, `UpstreamError`) — never a bare `Exception`.
- Selectors live in `sources/parsing.py` only. Fixture tests must not hit the network.
- Adding a backend: implement `TorrentSource` in `sources/<name>.py`, register it in `sources/factory.py` and the `source` literal in `config.py`, add fixtures + tests. Tools and CLI pick it up automatically.
- Do not print or commit secrets. Do not add credentials to fixtures, tests, or the README.
- On this Mac, commit with `git -c commit.gpgsign=false commit` if GPG pinentry is unavailable.
