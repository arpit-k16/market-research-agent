"""Free, keyless data sources: DuckDuckGo search, web pages, Wikipedia and Hacker News.

Every piece of text that reaches the model is stored in an Evidence log keyed by its URL, so figures in the
final report can be checked against the exact source they cite.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import quote, urlparse

import requests

from .config import settings

UA = {"User-Agent": "Mozilla/5.0 (compatible; MarketResearchAgent/1.0; portfolio project)"}
SEARCH_TIMEOUT_S = 30
_SEARCH_LOCK = threading.Lock()
_LAST_SEARCH = [0.0]


def norm_url(u: str) -> str:
    u = (u or "").strip().rstrip(".,);]")
    p = urlparse(u if "://" in u else "https://" + u)
    host = (p.netloc or "").lower().removeprefix("www.")
    return f"{host}{p.path.rstrip('/')}".lower()


@dataclass
class Evidence:
    by_url: dict[str, str] = field(default_factory=dict)
    titles: dict[str, str] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, url: str, text: str, title: str = "") -> None:
        if not url or not text:
            return
        k = norm_url(url)
        with self.lock:
            self.by_url[k] = (self.by_url.get(k, "") + "\n" + text).strip()
            if title and k not in self.titles:
                self.titles[k] = title

    def text_for(self, url: str) -> str:
        k = norm_url(url)
        if k in self.by_url:
            return self.by_url[k]
        hits = [v for key, v in self.by_url.items() if len(key) > 10 and (k.startswith(key) or key.startswith(k))]
        return "\n".join(hits)

    def has(self, url: str) -> bool:
        return bool(self.text_for(url))


# ------------------------------------------------------------------ search
def web_search(query: str, n: int | None = None, ev: Evidence | None = None, gap: float = 1.2,
               runner=subprocess.run) -> list[dict]:
    """DuckDuckGo via `ddgs`, run in a child process so a native crash or hang costs one query, not the app."""
    code = ("import json, sys\nfrom ddgs import DDGS\n"
            "print(json.dumps(list(DDGS().text(sys.argv[1], region=sys.argv[3], max_results=int(sys.argv[2])))))")
    with _SEARCH_LOCK:                                   # be polite: one search at a time, short gap
        wait = _LAST_SEARCH[0] + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            proc = runner([sys.executable, "-c", code, query, str(n or settings.search_results), settings.region],
                          capture_output=True, text=True, timeout=SEARCH_TIMEOUT_S, encoding="utf-8")
        except subprocess.TimeoutExpired:
            return []
        finally:
            _LAST_SEARCH[0] = time.monotonic()
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    try:
        raw = json.loads(proc.stdout.strip().splitlines()[-1])
    except json.JSONDecodeError:
        return []
    out = [{"title": r.get("title", ""), "url": r.get("href", ""), "snippet": r.get("body", "")} for r in raw]
    if ev is not None:
        for r in out:
            ev.add(r["url"], f"{r['title']}\n{r['snippet']}", r["title"])
    return out


# ------------------------------------------------------------------ pages
def fetch_page(url: str, ev: Evidence | None = None, max_chars: int | None = None, http=requests) -> str:
    """Readable text of a web page (or PDF), capped in size and time."""
    max_chars = max_chars or settings.page_chars
    try:
        r = http.get(url, headers=UA, timeout=15, stream=True)
        r.raise_for_status()
        body, start = b"", time.monotonic()
        for chunk in r.iter_content(65536):
            body += chunk
            if len(body) > 2_000_000 or time.monotonic() - start > 20:
                break
    except Exception:
        return ""
    ctype = (getattr(r, "headers", {}) or {}).get("content-type", "")
    if "pdf" in ctype or body[:5] == b"%PDF-":
        text = _pdf_text(body)
    else:
        text = html_to_text(body.decode(getattr(r, "encoding", None) or "utf-8", errors="replace"))
    text = text[:max_chars]
    if ev is not None and text:
        ev.add(url, text)
    return text


def html_to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header|form)[^>]*>.*?</\1>", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h\d|tr)>", "\n", html)
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"&nbsp;", " ", text)
    text = re.sub(r"&amp;", "&", text)
    text = re.sub(r"&#?\w+;", " ", text)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if len(ln) > 25)


def _pdf_text(data: bytes) -> str:
    try:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(data)
        return "\n".join(pdf[i].get_textpage().get_text_range() for i in range(min(len(pdf), 8)))
    except Exception:
        return ""


# ------------------------------------------------------------------ Wikipedia
def wikipedia(name: str, ev: Evidence | None = None, http=requests) -> dict | None:
    try:
        s = http.get("https://en.wikipedia.org/w/api.php", headers=UA, timeout=12, params={
            "action": "query", "list": "search", "srsearch": name, "srlimit": 1, "format": "json"}).json()
        hits = s.get("query", {}).get("search", [])
        if not hits:
            return None
        title = hits[0]["title"]
        if not _same_entity(name, title):
            return None
        d = http.get("https://en.wikipedia.org/api/rest_v1/page/summary/" + quote(title.replace(" ", "_")),
                     headers=UA, timeout=12).json()
    except Exception:
        return None
    url = (d.get("content_urls", {}).get("desktop", {}) or {}).get("page") or f"https://en.wikipedia.org/wiki/{quote(title)}"
    out = {"title": d.get("title", title), "description": d.get("description", ""), "extract": d.get("extract", ""), "url": url}
    if ev is not None:
        ev.add(url, out["extract"], f"Wikipedia: {out['title']}")
    return out


def _same_entity(query: str, title: str) -> bool:
    q = set(re.findall(r"[a-z0-9]+", query.lower())) - {"inc", "ltd", "app", "the", "ai"}
    t = set(re.findall(r"[a-z0-9]+", title.lower()))
    return bool(q) and len(q & t) / len(q) >= 0.5


# ------------------------------------------------------------------ Hacker News (community buzz)
def hacker_news(name: str, ev: Evidence | None = None, http=requests, days: int = 365) -> dict:
    since = int(time.time()) - days * 86400
    try:
        d = http.get("https://hn.algolia.com/api/v1/search", headers=UA, timeout=12, params={
            "query": f'"{name}"', "tags": "story", "numericFilters": f"created_at_i>{since}", "hitsPerPage": 5}).json()
    except Exception:
        return {"mentions": None, "top": []}
    top = [{"title": h.get("title"), "points": h.get("points") or 0, "comments": h.get("num_comments") or 0,
            "url": f"https://news.ycombinator.com/item?id={h.get('objectID')}"} for h in d.get("hits", [])]
    res = {"mentions": d.get("nbHits"), "top": top}
    if ev is not None:
        for t in top:
            ev.add(t["url"], f"{t['title']} ({t['points']} points, {t['comments']} comments)", t["title"])
    return res
