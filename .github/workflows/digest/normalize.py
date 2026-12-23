"""Normalize raw feed items: clean titles, extract source/domain/date, assign a
region hint, and resolve Google News redirect links to the publisher URL."""
from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime

from . import net
from .fetch import RawItem

log = logging.getLogger(__name__)

GOOGLE_ID_RE = re.compile(r"news\.google\.com/(?:rss/)?(?:articles|read)/([A-Za-z0-9_-]+)")
TRACKING_PARAMS = re.compile(r"^(utm_|fbclid$|gclid$|ocid$|cmpid$|ref$|ito$|guccounter)")


@dataclass
class Item:
    title: str
    url: str              # publisher URL if resolved, else the Google link
    google_url: str
    guid: str
    source: str
    domain: str
    published: datetime | None
    region: str           # "primary" | "secondary" (hint; the LLM makes the final call)
    query_name: str
    resolved: bool = False
    on_topic: bool = True  # headline matched a topic pattern (set by prefilter)

    def title_key(self) -> str:
        norm = re.sub(r"[^a-z0-9]+", " ", f"{self.source} {self.title}".lower()).strip()
        return hashlib.sha1(norm.encode()).hexdigest()[:16]

    def keys(self) -> list[str]:
        """Identity keys used for dedup against state."""
        keys = [f"g:{self.guid}", f"t:{self.title_key()}"]
        if self.resolved:
            keys.append(f"u:{canonical_url(self.url)}")
        return keys


def clean_title(raw: str, source: str) -> str:
    # Feeds are sometimes double-encoded ("&amp;#39;"), so unescape twice.
    t = html.unescape(html.unescape(raw or ""))
    t = re.sub(r"\s+", " ", t).strip()
    # Google News titles end with " - Source Name".
    for sep in (" - ", " – ", " | "):
        if source and t.endswith(sep + source):
            return t[: -len(sep + source)].rstrip()
    return t


def domain_of(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def canonical_url(url: str) -> str:
    p = urllib.parse.urlparse(url)
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query) if not TRACKING_PARAMS.match(k)]
    host = p.netloc.lower().removeprefix("www.")
    return urllib.parse.urlunparse(("https", host, p.path.rstrip("/"), "",
                                    urllib.parse.urlencode(q), ""))


def region_hint(source: str, domain: str, query_region: str, cfg: dict) -> str:
    prim = cfg["regions"]["primary"]
    s = source.lower()
    if any(h.lower() in s or h.lower() in domain for h in prim["source_hints"]):
        return "primary"
    if any(domain.endswith(suf) for suf in prim["domain_suffixes"]):
        return "primary"
    return query_region


def normalize(raw: RawItem, cfg: dict) -> Item:
    source = html.unescape(raw.source_name).strip() or domain_of(raw.source_url) or "unknown"
    domain = domain_of(raw.source_url) if raw.source_url else ""
    return Item(
        title=clean_title(raw.title, source),
        url=raw.link,
        google_url=raw.link,
        guid=raw.guid,
        source=source,
        domain=domain,
        published=raw.published,
        region=region_hint(source, domain, raw.region, cfg),
        query_name=raw.query_name,
    )


# --------------------------------------------------------------------------
# Google News link resolution.
# Google News RSS links (news.google.com/rss/articles/<id>) no longer HTTP-redirect.
# Old-style ids embed the URL in base64; new-style ids need a signed lookup
# against Google's batchexecute endpoint. This is undocumented and may change:
# on any failure we keep the Google link, which still opens the article.
# --------------------------------------------------------------------------

def is_google_link(url: str) -> bool:
    return bool(GOOGLE_ID_RE.search(url))


def _decode_legacy(gid: str) -> str | None:
    try:
        raw = base64.urlsafe_b64decode(gid + "=" * (-len(gid) % 4))
    except (ValueError, base64.binascii.Error):
        return None
    if b"AU_yqL" in raw:  # new-format id: no URL inside
        return None
    m = re.search(rb"https?://[\x21-\x7e]+", raw)
    return m.group(0).decode("ascii") if m else None


def _decode_batchexecute(gid: str, timeout: float) -> str | None:
    page = net.request(f"https://news.google.com/rss/articles/{gid}", timeout=timeout).text
    sig = re.search(r'data-n-a-sg="([^"]+)"', page)
    ts = re.search(r'data-n-a-ts="([^"]+)"', page)
    if not (sig and ts):
        return None
    inner = (
        '["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,null,'
        'null,null,0,1],"X","X",1,[1,1,1],1,1,null,0,0,null,0],'
        f'"{gid}",{ts.group(1)},"{sig.group(1)}"]'
    )
    body = "f.req=" + urllib.parse.quote(json.dumps([[["Fbv4je", inner, None, "generic"]]]))
    resp = net.request(
        "https://news.google.com/_/DotsSplashUi/data/batchexecute",
        method="POST", data=body, timeout=timeout,
        headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
    )
    for chunk in resp.text.split("\n"):
        if "garturlres" not in chunk:
            continue
        for row in json.loads(chunk):
            if isinstance(row, list) and len(row) > 2 and row[1] == "Fbv4je" and row[2]:
                payload = json.loads(row[2])
                if isinstance(payload, list) and len(payload) > 1 and str(payload[1]).startswith("http"):
                    return payload[1]
    return None


def resolve_google_link(url: str, timeout: float = 15) -> str | None:
    m = GOOGLE_ID_RE.search(url)
    if not m:
        return url
    gid = m.group(1)
    return _decode_legacy(gid) or _decode_batchexecute(gid, timeout)


def resolve_links(items: list[Item], cfg: dict) -> None:
    """Resolve publisher URLs in place, in parallel, bounded by max_resolve."""
    fc = cfg["fetch"]
    if not fc["resolve_urls"]:
        return
    targets = [i for i in items if is_google_link(i.url)][: fc["max_resolve"]]
    if not targets:
        return

    def work(item: Item) -> str | None:
        try:
            return resolve_google_link(item.url, timeout=fc["timeout_seconds"])
        except Exception as e:  # noqa: BLE001
            log.debug("resolve failed for %s: %s", item.title[:60], e)
            return None

    with ThreadPoolExecutor(max_workers=fc["resolve_workers"]) as ex:
        results = list(ex.map(work, targets))
    ok = 0
    for item, real in zip(targets, results):
        if real and not is_google_link(real):
            item.url = real
            item.resolved = True
            item.domain = item.domain or domain_of(real)
            ok += 1
    level = logging.WARNING if ok < len(targets) * 0.5 else logging.INFO
    log.log(level, "resolve %d/%d Google News links to publisher URLs", ok, len(targets))
