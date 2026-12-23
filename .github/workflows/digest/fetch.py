"""Fetch layer. Every provider returns RawItem objects, so swapping Google News RSS
for a paid news API means adding one class and registering it in PROVIDERS."""
from __future__ import annotations

import logging
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from . import net

log = logging.getLogger(__name__)


@dataclass
class RawItem:
    title: str
    link: str
    guid: str
    source_name: str
    source_url: str
    published: datetime | None
    region: str          # "primary" | "secondary": which query found it
    query_name: str


class NewsProvider:
    """Interface: fetch() returns (items, errors). Errors are per-query strings;
    one bad query must not sink the run."""

    def __init__(self, fetch_cfg: dict):
        self.cfg = fetch_cfg

    def fetch(self) -> tuple[list[RawItem], list[str]]:
        raise NotImplementedError


class GoogleNewsRSS(NewsProvider):
    BASE = "https://news.google.com/rss/search"

    def query_url(self, q: dict) -> str:
        ed = self.cfg["editions"][q["edition"]]
        params = {"q": f'{q["q"]} when:{self.cfg["lookback"]}',
                  "hl": ed["hl"], "gl": ed["gl"], "ceid": ed["ceid"]}
        return f"{self.BASE}?{urllib.parse.urlencode(params)}"

    def fetch(self) -> tuple[list[RawItem], list[str]]:
        items: list[RawItem] = []
        errors: list[str] = []
        for q in self.cfg["queries"]:
            name = q.get("name") or q["q"][:40]
            try:
                resp = net.request_with_retries(self.query_url(q),
                                                timeout=self.cfg["timeout_seconds"])
                got = parse_rss(resp.body, region=q["region"], query_name=name)
                log.info("fetch  %-26s %3d items", name, len(got))
                items.extend(got)
            except Exception as e:  # noqa: BLE001 - log and continue with other queries
                log.error("fetch  %-26s FAILED: %s", name, e)
                errors.append(f"{name}: {e}")
        return items, errors


def parse_rss(xml_bytes: bytes, *, region: str, query_name: str) -> list[RawItem]:
    root = ET.fromstring(xml_bytes)
    out = []
    for it in root.iter("item"):
        link = (it.findtext("link") or "").strip()
        src = it.find("source")
        out.append(RawItem(
            title=it.findtext("title") or "",
            link=link,
            guid=(it.findtext("guid") or link).strip(),
            source_name=(src.text or "").strip() if src is not None else "",
            source_url=src.get("url", "") if src is not None else "",
            published=_parse_date(it.findtext("pubDate")),
            region=region,
            query_name=query_name,
        ))
    return out


def _parse_date(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        d = parsedate_to_datetime(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


PROVIDERS: dict[str, type[NewsProvider]] = {
    "google_news_rss": GoogleNewsRSS,
}


def build_provider(cfg: dict) -> NewsProvider:
    name = cfg["fetch"]["provider"]
    if name not in PROVIDERS:
        raise ValueError(f"unknown fetch provider {name!r}; known: {sorted(PROVIDERS)}")
    return PROVIDERS[name](cfg["fetch"])
