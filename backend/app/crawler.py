"""
Crawls a website (same domain only) and returns the readable text of each page.
Safety rules built in: public addresses only (no localhost / internal IPs),
robots.txt respected, size and page limits, polite delay.
"""
import asyncio
import ipaddress
import re
import socket
from collections import deque
from dataclasses import dataclass
from urllib.parse import urljoin, urldefrag, urlparse
from urllib.robotparser import RobotFileParser

import httpx
import trafilatura
from lxml import html as lxml_html

USER_AGENT = "SupportWidgetBot/0.1"
MAX_BYTES = 2_000_000
MIN_TEXT_CHARS = 200
MAX_PAGE_WORDS = 8000          # a single page can't flood the knowledge base
EXCLUDED_PATH_PARTS = ("release-notes", "changelog", "change-log", "releases")
SKIP_EXTENSIONS = (
    ".pdf", ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".ico", ".zip", ".gz",
    ".mp4", ".mp3", ".avi", ".mov", ".css", ".js", ".json", ".xml", ".woff", ".woff2",
    ".ttf", ".exe", ".dmg", ".csv", ".xlsx", ".docx", ".pptx",
)


class UnsafeURL(ValueError):
    pass


@dataclass
class Page:
    url: str
    title: str
    text: str


# Common language codes used as URL prefixes for translated copies of a site (/de/, /fr/ ...)
LANG_PREFIXES = {
    "de", "es", "fr", "hi", "ja", "ko", "pt", "ru", "zh", "it", "nl", "tr", "ar", "pl",
    "vi", "uk", "fa", "he", "th", "cs", "el", "ro", "hu", "da", "fi", "bn",
}


_TERMINAL_SIGNATURE = re.compile(r'<font color="#|<span style="background-color')
_TERMINAL_TAGS = re.compile(r"</?(?:font|span|u|b)\b[^>]*>")


def _strip_terminal_markup(text: str) -> str:
    """Some docs show terminal output as colour-styled HTML (<font color=...>, <span style=...>), which the
    extractor keeps as literal tags. Remove those tags, but only on pages that clearly contain that rendering,
    so real HTML in code samples elsewhere is left alone."""
    if not _TERMINAL_SIGNATURE.search(text):
        return text
    return _TERMINAL_TAGS.sub("", text)


_LANG_MENU_LINE = re.compile(r"^[a-z]{2,3}(-[a-z]{2,4})? - \S", re.IGNORECASE)   # e.g. "de - Deutsch"
_NAV_LINES = {"skip to content", "skip to main content"}


def _clean_lines(text: str) -> str:
    """Remove navigation leftovers: 'Skip to content' and language-switcher entries."""
    kept = []
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.lower() in _NAV_LINES or _LANG_MENU_LINE.match(stripped):
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def _cap_words(text: str, limit: int = MAX_PAGE_WORDS) -> str:
    out, total = [], 0
    for line in text.split("\n"):
        n = len(line.split())
        if total + n > limit:
            break
        out.append(line)
        total += n
    return "\n".join(out)


def _is_other_language_path(url: str, primary_lang: str | None, start_path: str) -> bool:
    """True for translated copies such as /de/... when the site's main language differs."""
    parts = urlparse(url).path.lower().split("/")
    seg = parts[1] if len(parts) > 1 else ""
    base = seg.split("-")[0]                      # zh-hant -> zh, pt-br -> pt
    if base not in LANG_PREFIXES or base == primary_lang:
        return False
    return not start_path.lower().startswith("/" + seg)


_CODE_CHARS = re.compile(r"[=(){}\[\]@<>;$\\]")
_CODE_STARTS = ("from ", "import ", "class ", "def ", "async ", "await ", "return ", "pip ", "uv ", "npm ", "$ ", "#")


def _looks_like_code(line: str) -> bool:
    """Repeated code lines (app = FastAPI()) are content, not page furniture, so they are never removed."""
    return bool(_CODE_CHARS.search(line)) or line.lstrip().startswith(_CODE_STARTS) or line.startswith((" ", "\t"))


def remove_boilerplate(pages: list["Page"], min_pages: int = 4, threshold: float = 0.5) -> list["Page"]:
    """Drop lines (banners, nav, footers) that repeat on at least half of all pages."""
    if len(pages) < min_pages:
        return pages
    counts: dict[str, int] = {}
    for pg in pages:
        for line in {ln.strip() for ln in pg.text.split("\n") if ln.strip()}:
            counts[line] = counts.get(line, 0) + 1
    common = {ln for ln, n in counts.items() if n / len(pages) >= threshold and not _looks_like_code(ln)}
    cleaned = []
    for pg in pages:
        kept = "\n".join(ln for ln in pg.text.split("\n") if ln.strip() not in common)
        if len(kept) >= MIN_TEXT_CHARS:
            cleaned.append(Page(url=pg.url, title=pg.title, text=kept))
    return cleaned


async def check_url_safe(url: str, allow_private: bool = False) -> None:
    """Block non-http URLs and anything that resolves to a private/internal address (SSRF)."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise UnsafeURL(f"unsupported URL: {url}")
    if allow_private:
        return
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, parsed.hostname, port, 0, socket.SOCK_STREAM)
    except socket.gaierror:
        raise UnsafeURL(f"cannot resolve host: {parsed.hostname}")
    for info in infos:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise UnsafeURL(f"blocked non-public address for {parsed.hostname}")


def normalize(url: str) -> str:
    url, _ = urldefrag(url)
    p = urlparse(url)
    path = p.path.rstrip("/") or "/"
    return p._replace(scheme=p.scheme.lower(), netloc=p.netloc.lower(), path=path).geturl()


def _host_key(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


async def _fetch(client: httpx.AsyncClient, url: str, allow_private: bool, max_redirects: int = 3):
    """GET with manual redirect handling so every hop is safety-checked.
    Returns (final_url, content_type, text) or None."""
    for _ in range(max_redirects + 1):
        await check_url_safe(url, allow_private)
        async with client.stream("GET", url) as resp:
            if resp.is_redirect:
                location = resp.headers.get("location")
                if not location:
                    return None
                url = urljoin(url, location)
                continue
            if resp.status_code != 200:
                return None
            ctype = resp.headers.get("content-type", "").lower()
            body = bytearray()
            async for part in resp.aiter_bytes():
                body += part
                if len(body) > MAX_BYTES:
                    return None
            text = bytes(body).decode(resp.encoding or "utf-8", errors="replace")
            return url, ctype, text
    return None


async def _load_robots(client, start_url, allow_private) -> RobotFileParser | None:
    p = urlparse(start_url)
    robots_url = f"{p.scheme}://{p.netloc}/robots.txt"
    try:
        result = await _fetch(client, robots_url, allow_private)
    except (UnsafeURL, httpx.HTTPError):
        return None
    if result is None:
        return None
    rp = RobotFileParser()
    rp.parse(result[2].splitlines())
    return rp


async def crawl(start_url: str, max_pages: int = 50, allow_private: bool = False, delay: float = 0.2) -> list[Page]:
    start_url = normalize(start_url)
    await check_url_safe(start_url, allow_private)
    host = _host_key(start_url)

    start_path = urlparse(start_url).path
    primary_lang: str | None = None
    blocked: set[str] = set()   # translated copies announced via hreflang tags

    pages: list[Page] = []
    seen = {start_url}
    queue = deque([start_url])
    visited = 0

    async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=15.0) as client:
        robots = await _load_robots(client, start_url, allow_private)

        while queue and visited < max_pages:
            url = queue.popleft()
            if robots is not None and not robots.can_fetch(USER_AGENT, url):
                continue
            visited += 1
            try:
                result = await _fetch(client, url, allow_private)
            except (UnsafeURL, httpx.HTTPError):
                continue
            if result is None:
                continue
            final_url, ctype, html_text = result
            if "html" not in ctype:
                continue

            try:
                doc = lxml_html.fromstring(html_text)
            except Exception:
                continue

            if primary_lang is None:
                lang_attr = (doc.get("lang") or "").strip().lower()
                primary_lang = lang_attr.split("-")[0] or None
            if primary_lang:
                for alt in doc.xpath('//link[@rel="alternate"][@hreflang]'):
                    alt_lang = (alt.get("hreflang") or "").lower().split("-")[0]
                    if alt_lang not in (primary_lang, "x") and alt.get("href"):
                        blocked.add(normalize(urljoin(final_url, alt.get("href"))))

            title = (doc.findtext(".//title") or "").strip()
            text = trafilatura.extract(html_text, url=final_url, include_tables=True)
            if not text or len(text) < MIN_TEXT_CHARS:      # sparse page: try harder to find content
                text = trafilatura.extract(html_text, url=final_url, include_tables=True, favor_recall=True)
            if text:
                text = _cap_words(_clean_lines(_strip_terminal_markup(text)))
            if text and len(text) >= MIN_TEXT_CHARS:
                pages.append(Page(url=final_url, title=title, text=text))

            for href in doc.xpath("//a/@href"):
                link = normalize(urljoin(final_url, href.strip()))
                lp = urlparse(link)
                if lp.scheme not in ("http", "https") or _host_key(link) != host:
                    continue
                if lp.path.lower().endswith(SKIP_EXTENSIONS) or link in seen or link in blocked:
                    continue
                if any(part in lp.path.lower() for part in EXCLUDED_PATH_PARTS):
                    continue
                if _is_other_language_path(link, primary_lang, start_path):
                    continue
                seen.add(link)
                queue.append(link)

            await asyncio.sleep(delay)

    return remove_boilerplate(pages)
