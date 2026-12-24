"""Deterministic filtering: blocklists, topic relevance, staleness, dedup, capping."""
from __future__ import annotations

import logging
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

from .normalize import Item, canonical_url

log = logging.getLogger(__name__)


def prefilter(items: list[Item], cfg: dict, now: datetime | None = None) -> tuple[list[Item], Counter]:
    f = cfg["filters"]
    blocked_sources = [s.lower() for s in f["source_blocklist"]]
    title_block = [re.compile(p) for p in f["title_blocklist_patterns"]]
    topic = [re.compile(p) for p in f["topic_patterns"]]
    offtopic = [re.compile(p) for p in f["offtopic_patterns"]]
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(hours=f["max_age_hours"])

    kept, stats = [], Counter()
    for it in items:
        hay = f"{it.source} {it.domain}".lower()
        on_topic = not topic or any(p.search(it.title) for p in topic)
        if any(b in hay for b in blocked_sources):
            stats["blocked_source"] += 1
        elif any(p.search(it.title) for p in title_block):
            stats["blocked_title"] += 1
        elif not on_topic and any(p.search(it.title) for p in offtopic):
            # Hard drop only when clearly off-topic AND no topic term. Headlines alone
            # often omit the topic word ("synthetic media rules"), so a missing topic
            # term is a ranking signal (see cap), not grounds to drop.
            stats["off_topic"] += 1
        elif len(it.title.split()) < f["min_title_words"]:
            stats["too_short"] += 1
        elif it.published and it.published < cutoff:
            stats["stale"] += 1
        else:
            it.on_topic = on_topic
            kept.append(it)
    return kept, stats


def dedupe_batch(items: list[Item]) -> list[Item]:
    """Drop exact duplicates within this run (same story picked up by two queries).
    Near-duplicates across outlets are left for the LLM to cluster."""
    seen: dict[str, Item] = {}
    out = []
    for it in items:
        k = it.title_key()
        if k in seen:
            if it.region == "primary":   # if any query saw it as primary, keep that hint
                seen[k].region = "primary"
            continue
        seen[k] = it
        out.append(it)
    return out


def drop_seen(items: list[Item], seen: dict) -> list[Item]:
    return [it for it in items if not any(k in seen for k in it.keys())]


def drop_seen_urls(items: list[Item], seen: dict) -> list[Item]:
    """Second pass after URL resolution: same article, new Google id."""
    out, batch = [], set()
    for it in items:
        if it.resolved:
            u = canonical_url(it.url)
            if f"u:{u}" in seen or u in batch:
                continue
            batch.add(u)
        out.append(it)
    return out


def cap(items: list[Item], limit: int, primary_share: float) -> list[Item]:
    """Headlines with a topic term first, then newest; a share of slots goes to primary-region items."""
    oldest = datetime.min.replace(tzinfo=timezone.utc)

    def newest(lst):
        return sorted(lst, key=lambda i: (i.on_topic, i.published or oldest), reverse=True)
    prim = newest([i for i in items if i.region == "primary"])
    sec = newest([i for i in items if i.region != "primary"])
    n_prim = min(len(prim), max(int(limit * primary_share), limit - len(sec)))
    chosen = prim[:n_prim] + sec[: limit - n_prim]
    if len(items) > limit:
        log.info("cap    %d -> %d items (%d primary, %d secondary)",
                 len(items), len(chosen), n_prim, len(chosen) - n_prim)
    return chosen


def order_cluster(idxs: list[int], items: list[Item], preferred: list[str]) -> list[int]:
    """Pick the cluster's lead link deterministically: a preferred outlet with a
    publisher URL, then any preferred outlet, then any publisher URL, else LLM order."""
    prefs = [p.lower() for p in preferred]

    def rank(pos_idx):
        pos, i = pos_idx
        it = items[i]
        hay = f"{it.source} {it.domain} {it.url if it.resolved else ''}".lower()
        pref = next((n for n, p in enumerate(prefs) if p in hay), len(prefs))
        # preferred+resolved, preferred, other resolved, other; ties keep config/LLM order
        return (pref == len(prefs), not it.resolved, pref, pos)
    return [i for _, i in sorted(enumerate(idxs), key=rank)]


_URL_DATE = re.compile(r"/(20\d\d)/(0?[1-9]|1[0-2])(?=[/-])")


def url_is_stale(url: str, today, max_days: int) -> bool:
    """True when the URL path carries a year/month older than max_days. Catches old
    articles that Google News re-dates. URLs without a date are never stale."""
    m = _URL_DATE.search(url)
    if not m:
        return False
    from datetime import date
    first = date(int(m.group(1)), int(m.group(2)), 1)
    last_day = (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return (today - last_day).days > max_days
