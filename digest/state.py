"""state.json: seen keys for dedup + a short story memory for NEW/UPDATE labelling."""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from pathlib import Path

log = logging.getLogger(__name__)
VERSION = 1


def empty_state() -> dict:
    return {"version": VERSION, "last_run": None, "seen": {}, "stories": [], "pool": {}}


def load(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        log.info("state  %s not found; starting fresh", p)
        return empty_state()
    try:
        data = json.loads(p.read_text("utf-8"))
    except json.JSONDecodeError as e:
        # Fail loudly: silently resetting would re-post two weeks of stories.
        raise RuntimeError(f"{p} is not valid JSON ({e}); fix or delete it") from e
    st = empty_state()
    st.update(data)
    log.info("state  loaded: %d seen keys, %d stories in memory", len(st["seen"]), len(st["stories"]))
    return st


def save(path: str | Path, state: dict) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1, ensure_ascii=False, sort_keys=True) + "\n", "utf-8")
    tmp.replace(p)


def prune(state: dict, today: date, days: int) -> None:
    cutoff = (today - timedelta(days=days)).isoformat()
    before = len(state["seen"]), len(state["stories"])
    state["seen"] = {k: d for k, d in state["seen"].items() if d >= cutoff}
    state["stories"] = [s for s in state["stories"] if s["date"] >= cutoff]
    log.info("state  pruned to %d days: seen %d->%d, stories %d->%d", days,
             before[0], len(state["seen"]), before[1], len(state["stories"]))


def prior_stories(state: dict, limit: int) -> list[dict]:
    """Recent stories, newest first, each tagged with a prompt reference P1..Pn."""
    recent = sorted(state["stories"], key=lambda s: s["date"], reverse=True)[:limit]
    return [dict(s, ref=f"P{i}") for i, s in enumerate(recent, 1)]


def mark_seen(state: dict, items, today: date) -> None:
    d = today.isoformat()
    for it in items:
        for k in it.keys():
            state["seen"][k] = d


def remember_stories(state: dict, curated, items, regions: dict, prior: list[dict], today: date) -> None:
    by_ref = {p["ref"]: p for p in prior}
    d = today.isoformat()
    existing = sum(1 for s in state["stories"] if s["date"] == d)
    for n, story in enumerate(curated.stories, existing + 1):
        rep = items[story.idxs[0]]
        region = story.region or rep.region
        prev = by_ref.get(story.prior_ref or "")
        state["stories"].append({
            "id": f"{d}-{n}",
            "date": d,
            "headline": story.headline or rep.title,
            "region": regions[region]["key"],
            "source": rep.source,
            "url": rep.url,
            "status": story.status,
            "prior_id": prev["id"] if prev else None,
        })


# ---- collection pool: items gathered by --collect runs during the day, used at post time
_POOL_FIELDS = ("title", "url", "google_url", "guid", "source", "domain", "region",
                "query_name", "resolved", "on_topic")


def pool_add(state: dict, items) -> int:
    pool = state.setdefault("pool", {})
    guids = {v["guid"] for v in pool.values()}
    added = 0
    for it in items:
        k = it.title_key()
        if k in pool or it.guid in guids:
            continue
        rec = {f: getattr(it, f) for f in _POOL_FIELDS}
        rec["published"] = it.published.isoformat() if it.published else None
        pool[k] = rec
        guids.add(it.guid)
        added += 1
    return added


def pool_items(state: dict) -> list:
    from datetime import datetime
    from .normalize import Item
    out = []
    for rec in state.get("pool", {}).values():
        d = dict(rec)
        d["published"] = datetime.fromisoformat(d["published"]) if d.get("published") else None
        out.append(Item(**d))
    return out
