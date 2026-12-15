"""Pure parsing helpers for IPTorrents HTML pages and the RSS feed.

Nothing here does network I/O: every function takes text and returns models
(or raises the typed errors). That keeps the parsers easy to test against
saved fixtures.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin

from lxml import etree
from lxml import html as lxml_html

from iptorrents_mcp.errors import AuthError, NotFoundError, ParseError
from iptorrents_mcp.models import Torrent, TorrentDetail

# ---------------------------------------------------------------------------
# Text, size, number and date helpers
# ---------------------------------------------------------------------------

_WS_RE = re.compile(r"\s+")

_SIZE_RE = re.compile(r"^\s*(?P<num>\d[\d,]*(?:\.\d+)?|\.\d+)\s*(?P<unit>[KMGTPE]?i?B?)\s*$", re.I)

_UNIT_BYTES: dict[str, int] = {
    "": 1,
    "B": 1,
    "K": 1024,
    "KB": 1024,
    "KIB": 1024,
    "M": 1024**2,
    "MB": 1024**2,
    "MIB": 1024**2,
    "G": 1024**3,
    "GB": 1024**3,
    "GIB": 1024**3,
    "T": 1024**4,
    "TB": 1024**4,
    "TIB": 1024**4,
    "P": 1024**5,
    "PB": 1024**5,
    "PIB": 1024**5,
    "E": 1024**6,
    "EB": 1024**6,
    "EIB": 1024**6,
}

_FORMAT_UNITS = ["B", "KB", "MB", "GB", "TB", "PB", "EB"]

_INT_TEXT_RE = re.compile(r"^\d[\d,]*$")
_INT_ANY_RE = re.compile(r"\d[\d,]*")
_THOUSANDS_RE = re.compile(r"^\d{1,3}(?:,\d{3})+$")


def normalize_text(text: str | None) -> str:
    """Collapse runs of whitespace (including non-breaking spaces) to single spaces."""
    if not text:
        return ""
    return _WS_RE.sub(" ", text.replace("\xa0", " ")).strip()


def parse_size(text: str | None) -> int | None:
    """Parse a human size such as ``"1.23 GB"`` or ``"700 MiB"`` into bytes.

    Uses binary multiples (1 KB = 1024 bytes), matching how torrent sites
    display sizes. Returns ``None`` when the text is not a size.
    """
    s = normalize_text(text)
    if not s:
        return None
    match = _SIZE_RE.match(s)
    if not match:
        return None
    number = match.group("num")
    unit = match.group("unit").upper()
    if "," in number and "." in number:
        number = number.replace(",", "")
    elif "," in number:
        if _THOUSANDS_RE.match(number):
            number = number.replace(",", "")
        else:
            number = number.replace(",", ".")
    try:
        value = float(number)
    except ValueError:
        return None
    multiplier = _UNIT_BYTES.get(unit)
    if multiplier is None:
        return None
    return int(round(value * multiplier))


def format_size(num_bytes: int | None) -> str:
    """Render bytes as a human-readable size (binary multiples)."""
    if num_bytes is None:
        return ""
    value = float(max(0, num_bytes))
    for unit in _FORMAT_UNITS[:-1]:
        if value < 1024 or unit == _FORMAT_UNITS[-2]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.2f} {unit}"
        value /= 1024
    return f"{value:.2f} {_FORMAT_UNITS[-1]}"


def parse_int(text: str | None) -> int:
    """Extract the first integer from text (commas allowed); 0 when absent."""
    s = normalize_text(text)
    match = _INT_ANY_RE.search(s)
    if not match:
        return 0
    try:
        return int(match.group(0).replace(",", ""))
    except ValueError:
        return 0


def _utc(
    year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0
) -> datetime | None:
    try:
        return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)
    except ValueError:
        return None


_DATE_PATTERNS: list[re.Pattern[str]] = [
    # 2025-01-02 12:34:56 / 2025-01-02T12:34 / 2025-01-02
    re.compile(
        r"(?P<y>\d{4})-(?P<mo>\d{1,2})-(?P<d>\d{1,2})(?:[ T](?P<h>\d{1,2}):(?P<mi>\d{2})(?::(?P<s>\d{2}))?)?"
    ),
    # 02-01-2025 12:34 (day-first, common on European tracker themes)
    re.compile(
        r"(?P<d>\d{1,2})-(?P<mo>\d{1,2})-(?P<y>\d{4})(?:[ T](?P<h>\d{1,2}):(?P<mi>\d{2})(?::(?P<s>\d{2}))?)?"
    ),
    # 02.01.2025 12:34
    re.compile(
        r"(?P<d>\d{1,2})\.(?P<mo>\d{1,2})\.(?P<y>\d{4})(?:[ T](?P<h>\d{1,2}):(?P<mi>\d{2})(?::(?P<s>\d{2}))?)?"
    ),
    # 01/02/2025 12:34 (month first)
    re.compile(
        r"(?P<mo>\d{1,2})/(?P<d>\d{1,2})/(?P<y>\d{4})(?:[ T](?P<h>\d{1,2}):(?P<mi>\d{2})(?::(?P<s>\d{2}))?)?"
    ),
]

_MONTH_NAMES = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_MONTH_FIRST_RE = re.compile(
    r"(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?P<d>\d{1,2}),?\s+(?P<y>\d{4})"
    r"(?:\s+(?P<h>\d{1,2}):(?P<mi>\d{2})(?::(?P<s>\d{2}))?)?",
    re.I,
)
_DAY_FIRST_RE = re.compile(
    r"(?P<d>\d{1,2})\s+(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?P<y>\d{4})"
    r"(?:\s+(?P<h>\d{1,2}):(?P<mi>\d{2})(?::(?P<s>\d{2}))?)?",
    re.I,
)


def parse_added(text: str | None) -> datetime | None:
    """Parse a timestamp found on a torrent row into an aware UTC datetime.

    Accepts ISO-like dates, day-first ``DD-MM-YYYY``, ``DD.MM.YYYY``,
    ``MM/DD/YYYY`` and month-name formats. Returns ``None`` when no date can
    be recognised (e.g. relative text such as ``"3 hours ago"``).
    """
    s = normalize_text(text)
    if not s:
        return None
    for pattern in _DATE_PATTERNS:
        match = pattern.search(s)
        if not match:
            continue
        parts = match.groupdict()
        value = _utc(
            int(parts["y"]),
            int(parts["mo"]),
            int(parts["d"]),
            int(parts.get("h") or 0),
            int(parts.get("mi") or 0),
            int(parts.get("s") or 0),
        )
        if value is not None:
            return value
    for pattern in (_MONTH_FIRST_RE, _DAY_FIRST_RE):
        match = pattern.search(s)
        if not match:
            continue
        parts = match.groupdict()
        month = _MONTH_NAMES.get(parts["mon"].lower()[:3])
        if month is None:
            continue
        value = _utc(
            int(parts["y"]),
            month,
            int(parts["d"]),
            int(parts.get("h") or 0),
            int(parts.get("mi") or 0),
            int(parts.get("s") or 0),
        )
        if value is not None:
            return value
    return None


_DETAIL_HREF_RE = re.compile(r"/t/(\d+)(?:/|$|\?|#)")
_GENERIC_ID_PATTERNS = (
    re.compile(r"/t/(\d+)(?:/|$|\?|#)"),
    re.compile(r"/?(?:details?|download)\.php/(\d+)(?:/|$|\?)"),
    re.compile(r"[?&]id=(\d+)\b"),
)


def extract_torrent_id(href: str | None) -> int | None:
    """Return the numeric torrent id from a details/download href, if any."""
    if not href:
        return None
    for pattern in _GENERIC_ID_PATTERNS:
        match = pattern.search(href)
        if match:
            return int(match.group(1))
    return None


def extract_info_hash(text: str | None) -> str | None:
    """Return a lowercase 40-hex info hash found in text."""
    if not text:
        return None
    match = re.search(r"\b([0-9a-fA-F]{40})\b", text)
    return match.group(1).lower() if match else None


def _join_url(base_url: str, href: str) -> str:
    base = base_url.rstrip("/") + "/"
    return urljoin(base, href.strip())


# ---------------------------------------------------------------------------
# HTML loading and login-page detection
# ---------------------------------------------------------------------------


def load_html(html_text: str) -> "lxml_html.HtmlElement":
    """Parse an HTML document/fragment with lxml, raising ParseError on garbage."""
    if not html_text or not html_text.strip():
        raise ParseError("Empty HTML document")
    try:
        doc = lxml_html.fromstring(html_text)
    except (etree.ParserError, ValueError) as exc:
        raise ParseError(f"Could not parse HTML: {exc}") from exc
    if doc is None:
        raise ParseError("Could not parse HTML document")
    return doc


def _find_torrents_table(doc: "lxml_html.HtmlElement"):
    tables = doc.xpath('//table[@id="torrents"]')
    if not tables:
        tables = doc.xpath(
            '//table[contains(concat(" ", normalize-space(@class), " "), " torrents ")]'
        )
    return tables[0] if tables else None


def has_login_form(doc: "lxml_html.HtmlElement") -> bool:
    """True when the page contains a username/password login form."""
    for form in doc.xpath("//form"):
        if not form.xpath(".//input[@type='password']"):
            continue
        action = (form.get("action") or "").lower()
        ident = " ".join(
            [form.get("id") or "", form.get("class") or "", form.get("name") or ""]
        ).lower()
        input_names = {(inp.get("name") or "").lower() for inp in form.xpath(".//input")}
        if any(key in action for key in ("login", "signin", "sign-in", "take_login", "takelogin")):
            return True
        if "login" in ident or "signin" in ident:
            return True
        if input_names & {"username", "uname", "user", "email", "login"}:
            return True
    return False


_LOGIN_HEAD_RE = re.compile(r"\b(log ?in|sign ?in)\b", re.I)
_LOGIN_PAGE_HINT_RE = re.compile(r"register|forgot|password|username|remember me", re.I)


def looks_like_login_page(doc: "lxml_html.HtmlElement", raw_html: str | None = None) -> bool:
    """Detect a login wall without relying on a naive substring check.

    A normal logged-in page can contain the words "sign in" in navigation or a
    footer, so the torrents table wins when it is present, and a password form
    is required when it is absent.
    """
    if has_login_form(doc):
        return True
    if _find_torrents_table(doc) is not None:
        return False
    heads = doc.xpath("//title/text() | //h1//text() | //h2//text()")
    head_text = " ".join(normalize_text(h) for h in heads if h)
    if _LOGIN_HEAD_RE.search(head_text) and _LOGIN_PAGE_HINT_RE.search(raw_html or ""):
        return True
    return False


# ---------------------------------------------------------------------------
# Torrent table parsing
# ---------------------------------------------------------------------------

_HEADER_ALIASES: dict[str, set[str]] = {
    "category": {"type", "category", "cat"},
    "name": {"name", "torrent", "title", "torrent name"},
    "size": {"size"},
    "added": {"added", "age", "date", "uploaded", "time"},
    "seeders": {"seeders", "seeds", "seeder", "s"},
    "leechers": {"leechers", "leech", "leechs", "l"},
    "downloads": {"completed", "downloads", "snatched", "c", "hits"},
    "freeleech": {"fl", "freeleech", "free"},
}


def _match_header(label: str) -> str | None:
    text = normalize_text(label).lower().strip(":")
    if not text:
        return None
    for field, aliases in _HEADER_ALIASES.items():
        if text in aliases:
            return field
    if text.startswith("size"):
        return "size"
    if text.startswith("seeder"):
        return "seeders"
    if text.startswith("leecher"):
        return "leechers"
    if text.startswith("download"):
        return "downloads"
    if text.startswith("categor"):
        return "category"
    if text.startswith("added") or text.startswith("upload"):
        return "added"
    return None


def _direct_cells(row) -> list:
    return [c for c in row if isinstance(c.tag, str) and c.tag.lower() in ("td", "th")]


def _cell_label(cell) -> str:
    text = normalize_text(cell.text_content())
    if text:
        return text
    for img in cell.xpath(".//img"):
        label = normalize_text(img.get("alt") or img.get("title") or "")
        if label:
            return label
    return normalize_text(cell.get("title") or cell.get("abbr") or "")


def _table_rows(table) -> list:
    rows = []
    for row in table.iter("tr"):
        ancestors = [
            a for a in row.iterancestors() if isinstance(a.tag, str) and a.tag.lower() == "table"
        ]
        if ancestors and ancestors[0] is not table:
            continue
        rows.append(row)
    return rows


def _is_header_row(row, cells: list) -> bool:
    if not cells:
        return False
    row_cls = (row.get("class") or "").lower()
    if "colhead" in row_cls:
        return True
    if any(c.tag.lower() == "th" for c in cells):
        return True
    if all("colhead" in (c.get("class") or "").lower() for c in cells):
        return True
    return False


def _detect_header(rows: list) -> tuple[dict[str, int], object | None]:
    """Return (column map, header row) from the first header-like row."""
    for row in rows:
        cells = _direct_cells(row)
        if not cells or not _is_header_row(row, cells):
            continue
        mapping: dict[str, int] = {}
        for idx, cell in enumerate(cells):
            field = _match_header(_cell_label(cell))
            if field is not None and field not in mapping:
                mapping[field] = idx
        if ("name" in mapping and len(mapping) >= 2) or len(mapping) >= 3:
            return mapping, row
        return {}, row
    return {}, None


def _token_hit(value: str | None) -> bool:
    if not value:
        return False
    lowered = value.lower()
    if "freeleech" in lowered:
        return True
    return "fl" in re.split(r"[^a-z0-9]+", lowered)


_FREELEECH_WORD_RE = re.compile(r"\bfreeleech\b", re.I)


def _row_freeleech(row, name_link=None, freeleech_cell=None) -> bool:
    """Detect freeleech badges/markers from classes, attributes and badge text.

    The torrent name itself (inside ``name_link``) is ignored so a title that
    happens to contain the word does not produce a false positive.
    """
    if freeleech_cell is not None:
        text = normalize_text(freeleech_cell.text_content()).lower()
        if re.search(r"\bfree(?:leech)?\b|\bfl\b|^yes$|^1$", text):
            return True
        for el in freeleech_cell.iter():
            if not isinstance(el.tag, str):
                continue
            for attr in ("class", "alt", "title", "src"):
                if _token_hit(el.get(attr)):
                    return True
    name_chain = set(name_link.iter()) if name_link is not None else set()
    for el in row.iter():
        if not isinstance(el.tag, str):
            continue
        for attr in ("class", "alt", "title", "src"):
            if _token_hit(el.get(attr)):
                return True
        if el not in name_chain:
            text = normalize_text(el.text or "")
            if text and _FREELEECH_WORD_RE.search(text):
                return True
            classes = re.split(r"[^a-z0-9]+", (el.get("class") or "").lower())
            if "fl" in classes and text.lower() in ("free", "fl", "fl!", "freeleech"):
                return True
        tail = normalize_text(el.tail or "")
        if tail and _FREELEECH_WORD_RE.search(tail):
            return True
    return False


_SIZE_WITH_UNIT_RE = re.compile(r"\d\s*[KMGTPE]i?B?\b|\b\d+\s*B\b", re.I)


def _parse_row(row, *, header_map: dict[str, int], base_url: str) -> Torrent | None:
    cells = _direct_cells(row)
    if len(cells) < 2:
        return None

    def mapped(field: str) -> int | None:
        idx = header_map.get(field)
        if idx is not None and 0 <= idx < len(cells):
            return idx
        return None

    # --- find the torrent details link (prefer /t/<id>/ over download.php)
    mapped_name_idx = mapped("name")
    order: list[int] = []
    if mapped_name_idx is not None:
        order.append(mapped_name_idx)
    order.extend(i for i in range(len(cells)) if i != mapped_name_idx)

    name_link = None
    name_idx: int | None = None
    torrent_id: int | None = None
    for strict in (True, False):
        for i in order:
            for anchor in cells[i].xpath(".//a[@href]"):
                href = anchor.get("href") or ""
                if strict:
                    match = _DETAIL_HREF_RE.search(href)
                    tid = int(match.group(1)) if match else None
                else:
                    tid = extract_torrent_id(href)
                if tid is not None:
                    name_link, name_idx, torrent_id = anchor, i, tid
                    break
            if name_link is not None:
                break
        if name_link is not None:
            break
    if name_link is None or name_idx is None or torrent_id is None:
        return None
    name = normalize_text("".join(name_link.itertext()))
    if not name:
        return None

    claimed: set[int] = {name_idx}

    # --- category
    cat_idx = mapped("category")
    if cat_idx in claimed:
        cat_idx = None
    if cat_idx is None:
        for i, cell in enumerate(cells):
            if i in claimed:
                continue
            if cell.xpath(".//img"):
                cat_idx = i
                break
    category = "Unknown"
    if cat_idx is not None:
        claimed.add(cat_idx)
        category_cell = cells[cat_idx]
        for img in category_cell.xpath(".//img"):
            alt = normalize_text(img.get("alt") or img.get("title") or "")
            if alt:
                category = alt
                break
        if category == "Unknown":
            text = normalize_text(category_cell.text_content())
            if text and len(text) <= 60:
                category = text

    # --- size (mapped header first, otherwise the first non-claimed size-like cell)
    size_idx = mapped("size")
    if size_idx in claimed:
        size_idx = None
    if size_idx is None:
        for i, cell in enumerate(cells):
            if i in claimed:
                continue
            text = normalize_text(cell.text_content())
            if text and _SIZE_WITH_UNIT_RE.search(text) and parse_size(text) is not None:
                size_idx = i
                break
    if size_idx is not None:
        claimed.add(size_idx)
    size_text = normalize_text(cells[size_idx].text_content()) if size_idx is not None else ""
    size_bytes = parse_size(size_text) if size_text else None

    # --- numeric counts: header mapping, then the trailing integer cells
    dl_idx, se_idx, le_idx = mapped("downloads"), mapped("seeders"), mapped("leechers")
    if dl_idx in claimed:
        dl_idx = None
    if se_idx in claimed:
        se_idx = None
    if le_idx in claimed:
        le_idx = None
    mapped_numeric = {idx for idx in (dl_idx, se_idx, le_idx) if idx is not None}
    if None in (dl_idx, se_idx, le_idx):
        tail = [
            i
            for i, cell in enumerate(cells)
            if i not in claimed
            and i not in mapped_numeric
            and _INT_TEXT_RE.match(normalize_text(cell.text_content()))
        ]
        # walk from the right: leechers, seeders, downloads (matches the table layout)
        if le_idx is None and tail:
            le_idx = tail.pop()
        if se_idx is None and tail:
            se_idx = tail.pop()
        if dl_idx is None and tail:
            dl_idx = tail.pop()

    def count_at(idx: int | None) -> int:
        if idx is None or not (0 <= idx < len(cells)):
            return 0
        return max(0, parse_int(normalize_text(cells[idx].text_content())))

    downloads = count_at(dl_idx)
    seeders = count_at(se_idx)
    leechers = count_at(le_idx)

    # --- added timestamp: mapped "Added" column, then .sub blocks in the name cell,
    #     then any remaining cell that carries a parseable date.
    added_text = ""
    added_idx = mapped("added")
    if added_idx is not None and added_idx < len(cells) and added_idx not in claimed:
        added_text = normalize_text(cells[added_idx].text_content())
        claimed.add(added_idx)
    if not added_text:
        sub_blocks = cells[name_idx].xpath(
            './/*[contains(concat(" ", normalize-space(@class), " "), " sub ")]'
        )
        parts = [normalize_text(el.text_content()) for el in sub_blocks]
        added_text = normalize_text(" ".join(p for p in parts if p))
    if not added_text:
        excluded = {name_idx, cat_idx, size_idx, dl_idx, se_idx, le_idx}
        for i, cell in enumerate(cells):
            if i in excluded:
                continue
            text = normalize_text(cell.text_content())
            if text and parse_added(text) is not None:
                added_text = text
                break
    added = parse_added(added_text) if added_text else None

    # --- freeleech
    freeleech = _row_freeleech(
        row,
        name_link=name_link,
        freeleech_cell=cells[mapped("freeleech")] if mapped("freeleech") is not None else None,
    )

    # --- download link
    hrefs = cells[name_idx].xpath(".//a[contains(@href, 'download.php')]/@href")
    if not hrefs:
        hrefs = row.xpath(".//a[contains(@href, 'download.php')]/@href")
    if hrefs:
        download_url = _join_url(base_url, hrefs[0])
    else:
        download_url = f"{base_url.rstrip('/')}/download.php/{torrent_id}/{torrent_id}.torrent"
    details_url = _join_url(base_url, name_link.get("href") or f"/t/{torrent_id}")

    return Torrent(
        id=torrent_id,
        name=name,
        category=category,
        size=size_text,
        size_bytes=size_bytes,
        seeders=seeders,
        leechers=leechers,
        downloads=downloads,
        added=added,
        added_raw=added_text or None,
        freeleech=freeleech,
        download_url=download_url,
        details_url=details_url,
    )


_NO_RESULTS_MARKERS = (
    "no results",
    "no torrents",
    "nothing found",
    "no matches",
    "found 0",
    "0 torrents",
)


def parse_search_page(html_text: str, *, base_url: str, limit: int | None = None) -> list[Torrent]:
    """Parse a search results page into :class:`Torrent` objects.

    Raises :class:`AuthError` for a login wall and :class:`ParseError` when the
    page is neither a login page nor a torrents table.
    """
    doc = load_html(html_text)
    table = _find_torrents_table(doc)
    if table is None:
        if looks_like_login_page(doc, html_text):
            raise AuthError(
                "Not logged in to IPTorrents (login form detected). "
                "Set IPTORRENTS_UID and IPTORRENTS_PASS cookies, or use the RSS source with IPTORRENTS_PASSKEY."
            )
        raise ParseError("No torrents table (table#torrents) found on the page")

    rows = _table_rows(table)
    header_map, header_row = _detect_header(rows)
    torrents: list[Torrent] = []
    body_rows = 0
    for row in rows:
        if row is header_row:
            continue
        cells = _direct_cells(row)
        if not cells:
            continue
        if _is_header_row(row, cells):
            continue
        body_rows += 1
        parsed = _parse_row(row, header_map=header_map, base_url=base_url)
        if parsed is not None:
            torrents.append(parsed)

    if not torrents:
        if body_rows == 0:
            return []
        table_text = normalize_text(table.text_content()).lower()
        if any(marker in table_text for marker in _NO_RESULTS_MARKERS):
            return []
        raise ParseError("Found table#torrents but none of its rows looked like torrents")
    if limit is not None:
        torrents = torrents[: max(0, limit)]
    return torrents


def _extract_info_hash_from_doc(doc: "lxml_html.HtmlElement") -> str | None:
    # label/value pairs in table cells, definition lists, labels, spans...
    for tr in doc.xpath("//tr"):
        cells = _direct_cells(tr)
        for i, cell in enumerate(cells[:-1]):
            label = normalize_text(cell.text_content()).lower().strip(":")
            if label == "info hash" or label.endswith("info hash"):
                found = extract_info_hash(normalize_text(cells[i + 1].text_content()))
                if found:
                    return found
    for label_el in doc.xpath("//dt | //th | //td | //label | //strong | //b | //span"):
        label = normalize_text(label_el.text_content()).lower().strip(":")
        if label != "info hash" and not label.endswith("info hash"):
            continue
        for candidate in label_el.xpath(
            "following-sibling::*[1] | parent::*/following-sibling::*[1]"
        ):
            found = extract_info_hash(normalize_text(candidate.text_content()))
            if found:
                return found
    for el in doc.xpath("//*[@id or @class]"):
        ident = ((el.get("id") or "") + " " + (el.get("class") or "")).lower()
        if "hash" in ident:
            found = extract_info_hash(normalize_text(el.text_content()))
            if found:
                return found
    return None


_DESC_IDENT_RE = re.compile(r"\b(description|desc|torrentdesc|torrent_description|nfo)\b")


def _extract_description(doc: "lxml_html.HtmlElement") -> str | None:
    for el in doc.xpath("//*[@id or @class]"):
        ident = ((el.get("id") or "") + " " + (el.get("class") or "")).lower()
        if _DESC_IDENT_RE.search(ident):
            text = normalize_text(el.text_content())
            if text:
                return text[:10000]
    return None


def parse_detail_page(html_text: str, *, base_url: str, torrent_id: int) -> TorrentDetail:
    """Parse a torrent detail page for ``torrent_id``.

    Raises :class:`AuthError` on a login wall and :class:`NotFoundError` when
    the page does not contain a row for ``torrent_id``.
    """
    doc = load_html(html_text)
    table = _find_torrents_table(doc)
    if table is None:
        if looks_like_login_page(doc, html_text):
            raise AuthError(
                "Not logged in to IPTorrents (login form detected). "
                "Detail pages need IPTORRENTS_UID and IPTORRENTS_PASS cookies."
            )
        raise NotFoundError(
            f"Torrent {torrent_id} was not found on the detail page (no torrents table)"
        )

    rows = _table_rows(table)
    header_map, header_row = _detect_header(rows)
    base: Torrent | None = None
    for row in rows:
        if row is header_row:
            continue
        cells = _direct_cells(row)
        if not cells or _is_header_row(row, cells):
            continue
        parsed = _parse_row(row, header_map=header_map, base_url=base_url)
        if parsed is not None and parsed.id == torrent_id:
            base = parsed
            break
    if base is None:
        raise NotFoundError(f"Torrent {torrent_id} was not found on the detail page")
    return TorrentDetail(
        **base.model_dump(),
        info_hash=_extract_info_hash_from_doc(doc),
        description=_extract_description(doc),
    )


# ---------------------------------------------------------------------------
# RSS feed parsing
# ---------------------------------------------------------------------------


def _local_name(tag: object) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower()


def _rss_child(element, name: str):
    target = name.lower()
    for child in element:
        if _local_name(child.tag) == target:
            return child
    return None


def _rss_child_text(element, name: str) -> str:
    child = _rss_child(element, name)
    if child is None:
        return ""
    return normalize_text("".join(child.itertext()))


def parse_pub_date(text: str | None) -> datetime | None:
    """Parse an RFC-822 RSS pubDate into an aware UTC datetime."""
    s = normalize_text(text)
    if not s:
        return None
    try:
        parsed = parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        return parse_added(s)
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def parse_rss_description(description: str | None) -> dict[str, object]:
    """Split a feed description like ``"17.3 GB; Movie/4K (S:73 L:1)"``.

    Returns ``{"size", "category", "seeders", "leechers", "freeleech"}``.
    Missing pieces fall back to safe defaults instead of raising.
    """
    raw = normalize_text(description)
    text = normalize_text(re.sub(r"<[^>]+>", " ", raw))
    size_text = ""
    rest = text
    if ";" in text:
        first, remainder = text.split(";", 1)
        if parse_size(first) is not None:
            size_text = normalize_text(first)
            rest = remainder.strip()
        else:
            rest = remainder.strip()
    elif parse_size(text) is not None:
        size_text = text
        rest = ""
    seeders = leechers = 0
    category = ""
    match = re.search(r"\(\s*S:\s*(\d[\d,]*)\s+L:\s*(\d[\d,]*)\s*\)", rest, re.I)
    if match:
        seeders = parse_int(match.group(1))
        leechers = parse_int(match.group(2))
        category = rest[: match.start()].strip(" ;-|")
    else:
        category = re.sub(r"\(\s*S:.*$", "", rest, flags=re.I).strip(" ;-|")
    if not category:
        category = "Unknown"
    freeleech = bool(re.search(r"\bfreeleech\b", text, re.I))
    return {
        "size": size_text,
        "category": category,
        "seeders": seeders,
        "leechers": leechers,
        "freeleech": freeleech,
    }


def _parse_rss_item(item, *, base_url: str) -> Torrent | None:
    title = _rss_child_text(item, "title")
    link = _rss_child_text(item, "link")
    guid = _rss_child_text(item, "guid")
    torrent_id = extract_torrent_id(link) or extract_torrent_id(guid)
    if torrent_id is None:
        return None
    if not title:
        title = f"Torrent {torrent_id}"
    description = _rss_child_text(item, "description")
    fields = parse_rss_description(description)
    size_text = str(fields["size"] or "")
    category = str(fields["category"] or "Unknown")

    enclosure = _rss_child(item, "enclosure")
    enclosure_url = ""
    length_bytes: int | None = None
    if enclosure is not None:
        enclosure_url = normalize_text(enclosure.get("url") or "")
        raw_length = normalize_text(enclosure.get("length") or "").replace(",", "")
        if raw_length.isdigit():
            length_bytes = int(raw_length)
    if enclosure_url:
        download_url = _join_url(base_url, enclosure_url)
    else:
        download_url = f"{base_url.rstrip('/')}/download.php/{torrent_id}/{torrent_id}.torrent"

    size_bytes = length_bytes if length_bytes is not None else parse_size(size_text)
    if not size_text and size_bytes is not None:
        size_text = format_size(size_bytes)

    pub_date_text = _rss_child_text(item, "pubDate")
    added = parse_pub_date(pub_date_text)
    details_url = _join_url(base_url, link) if link else f"{base_url.rstrip('/')}/t/{torrent_id}"

    return Torrent(
        id=torrent_id,
        name=title,
        category=category,
        size=size_text,
        size_bytes=size_bytes,
        seeders=int(fields["seeders"] or 0),
        leechers=int(fields["leechers"] or 0),
        downloads=0,
        added=added,
        added_raw=pub_date_text or None,
        freeleech=bool(fields["freeleech"]),
        download_url=download_url,
        details_url=details_url,
    )


def parse_rss_feed(xml_text: str, *, base_url: str) -> list[Torrent]:
    """Parse an IPTorrents ``t.rss`` feed into :class:`Torrent` objects."""
    if not xml_text or not xml_text.strip():
        raise ParseError("Empty RSS feed")
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError as exc:
        raise ParseError(f"Could not parse RSS feed as XML: {exc}") from exc
    channel = None
    if _local_name(root.tag) == "channel":
        channel = root
    elif _local_name(root.tag) == "rss":
        channel = _rss_child(root, "channel")
    else:
        for element in root.iter():
            if _local_name(element.tag) == "channel":
                channel = element
                break
    if channel is None:
        raise ParseError("RSS document has no <channel>")

    torrents: list[Torrent] = []
    for item in channel:
        if _local_name(item.tag) != "item":
            continue
        parsed = _parse_rss_item(item, base_url=base_url)
        if parsed is not None:
            torrents.append(parsed)
    return torrents
