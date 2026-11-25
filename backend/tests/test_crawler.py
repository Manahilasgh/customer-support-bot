import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.chunker import chunk_text
from app.crawler import Page, UnsafeURL, _cap_words, _clean_lines, _strip_terminal_markup, check_url_safe, crawl, remove_boilerplate

LOREM = (
    "Our refund policy allows customers to request a full refund within thirty days of purchase. "
    "To start a refund, open the billing page in your account and press the refund button. "
    "Refunds are returned to the original payment method within five to seven business days. "
)

def page(title, body, links=(), head_extra=""):
    anchors = "".join(f'<a href="{h}">link</a> ' for h in links)
    return f"<html lang=\"en\"><head><title>{title}</title>{head_extra}</head><body><nav>{anchors}</nav><article><h1>{title}</h1><p>{body}</p><p>{body}</p></article></body></html>"

PAGES = {
    "/": page("Home", LOREM, ["/a", "/b/", "/private/secret", "/file.pdf", "https://other.example/x", "/de/", "/ga/", "/zh-hant/", "/changelog"],
              head_extra='<link rel="alternate" hreflang="ga" href="/ga/">'),
    "/de/": page("German", "Deutsch. " + LOREM),
    "/ga/": page("Irish", "Gaeilge. " + LOREM),
    "/zh-hant/": page("Chinese", "Zhongwen. " + LOREM),
    "/changelog": page("Changelog", "Version notes. " + LOREM),
    "/terminal": ("<html lang=\"en\"><head><title>Terminal</title></head><body><article><h1>Run it</h1><p>" + LOREM + "</p>"
                  "<pre><code>$ &lt;font color=\"#4E9A06\"&gt;uv run fastapi&lt;/font&gt; dev\n"
                  "&lt;span style=\"background-color:#009485\"&gt; server &lt;/span&gt;  Server started</code></pre>"
                  "<p>" + LOREM + "</p></article></body></html>"),
    "/a": page("Page A", "Alpha content. " + LOREM, ["/", "/b"]),
    "/b": page("Page B", "Bravo content. " + LOREM),
    "/private/secret": page("Secret", "Hidden content. " + LOREM),
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/robots.txt":
            body, ctype = "User-agent: *\nDisallow: /private\n", "text/plain"
        elif self.path in PAGES:
            body, ctype = PAGES[self.path], "text/html"
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


async def test_crawls_same_domain_pages_and_respects_robots(site):
    pages = await crawl(site, max_pages=10, allow_private=True, delay=0)
    titles = sorted(p.title for p in pages)
    assert titles == ["Home", "Page A", "Page B"]      # no Secret (robots), no pdf, no external


async def test_max_pages_limit(site):
    pages = await crawl(site, max_pages=1, allow_private=True, delay=0)
    assert len(pages) == 1


async def test_extracted_text_has_no_nav_junk(site):
    pages = await crawl(site, max_pages=1, allow_private=True, delay=0)
    assert "refund" in pages[0].text.lower()


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8000", "http://localhost/", "http://169.254.169.254/latest/meta-data",
    "http://10.0.0.5/", "http://192.168.1.1/", "ftp://example.com/", "file:///etc/passwd",
])
async def test_unsafe_urls_blocked(url):
    with pytest.raises(UnsafeURL):
        await check_url_safe(url)


def test_chunker_sizes_and_overlap():
    text = "\n".join(" ".join(f"w{i}_{j}" for j in range(120)) for i in range(10))  # 1200 words
    chunks = chunk_text(text, target_words=350, overlap_words=50)
    assert len(chunks) >= 3
    assert all(len(c.split()) <= 420 for c in chunks)
    # consecutive chunks share the overlap
    assert chunks[0].split()[-10:] == chunks[1].split()[40:50]
    # nothing lost
    assert "w0_0" in chunks[0] and "w9_119" in chunks[-1]


def test_chunker_handles_one_huge_paragraph():
    chunks = chunk_text(" ".join(["word"] * 1000))
    assert len(chunks) >= 3


async def test_translated_copies_are_skipped(site):
    pages = await crawl(site, max_pages=20, allow_private=True, delay=0)
    titles = {p.title for p in pages}
    assert "German" not in titles   # skipped by the /de/ language-prefix rule
    assert "Irish" not in titles    # skipped by the hreflang tag


def test_boilerplate_lines_removed_when_repeated_on_most_pages():
    banner = "Join our big conference on October 28 in Amsterdam"
    pages = [Page(f"https://x.test/{i}", f"T{i}", f"{banner}\n" + (f"Unique content number {i}. " * 15)) for i in range(5)]
    cleaned = remove_boilerplate(pages)
    assert len(cleaned) == 5
    assert all(banner not in p.text for p in cleaned)
    assert all("Unique content" in p.text for p in cleaned)


def test_boilerplate_untouched_for_tiny_sites():
    banner = "Shared line that is also real content here"
    pages = [Page(f"https://x.test/{i}", "T", f"{banner}\n" + ("Unique text. " * 30)) for i in range(3)]
    assert remove_boilerplate(pages) == pages


async def test_regional_language_folders_and_changelogs_skipped(site):
    pages = await crawl(site, max_pages=30, allow_private=True, delay=0)
    titles = {p.title for p in pages}
    assert "Chinese" not in titles      # /zh-hant/ counts as a translation
    assert "Changelog" not in titles    # release notes would flood the knowledge base


def test_clean_lines_removes_nav_leftovers():
    raw = "Skip to content\nde - Deutsch\nzh-hant - Chinese\nReal content line\nUse the - flag"
    assert _clean_lines(raw) == "Real content line\nUse the - flag"


def test_cap_words_limits_page_size():
    text = "\n".join("word " * 100 for _ in range(200))   # 20,000 words
    capped = _cap_words(text, limit=8000)
    assert len(capped.split()) <= 8000
    assert len(capped.split()) > 7800


def test_repeated_code_lines_are_never_removed_as_boilerplate():
    code = 'from fastapi import FastAPI\napp = FastAPI()\n@app.get("/")\nasync def root():\n    return {"message": "Hello World"}'
    pages = [Page(f"https://x.test/{i}", f"T{i}", f"Topic {i} explains something useful about this feature. " * 4 + "\n" + code)
             for i in range(6)]
    for p in remove_boilerplate(pages):
        assert "app = FastAPI()" in p.text and "    return" in p.text


def test_chunker_keeps_line_breaks_and_indentation():
    code = 'async def root():\n    if True:\n        return {"message": "Hello World"}'
    chunk = chunk_text("Intro text.\n" + code)[0]
    assert chunk == "Intro text.\n" + code


def test_chunk_overlap_repeats_the_end_of_the_previous_chunk():
    lines = [f"line{i} " + "w " * 99 for i in range(8)]            # 8 lines of 100 words
    chunks = chunk_text("\n".join(lines), target_words=250, overlap_words=100)
    assert len(chunks) >= 3
    assert chunks[0].split("\n")[-1] in chunks[1]


TERMINAL = ('$ <font color="#4E9A06">uv run fastapi</font> dev\n'
            '<span style="background-color:#009485"><font color="#D3D7CF"> FastAPI </font></span>  Starting development server\n'
            '<u style="text-decoration-style:solid">from </u><u style="text-decoration-style:solid"><b>main</b></u> import app\n'
            '<b>fastapi run</b>')


def test_terminal_colour_markup_is_stripped_from_pages_that_have_it():
    out = _strip_terminal_markup(TERMINAL)
    for tag in ("<font", "<span", "<u", "<b>", "</"):
        assert tag not in out
    assert "uv run fastapi dev" in out and "Starting development server" in out and "from main import app" in out


def test_real_html_in_code_samples_is_left_alone():
    code = "<span class='x'>hello</span>\n<b>bold</b>"          # no terminal-colour signature on this page
    assert _strip_terminal_markup(code) == code


async def test_crawl_removes_terminal_markup_from_the_text_it_returns(site):
    pages = await crawl(site + "/terminal", max_pages=1, allow_private=True, delay=0)
    assert len(pages) == 1
    assert "uv run fastapi dev" in pages[0].text
    assert "<font" not in pages[0].text and "<span" not in pages[0].text
