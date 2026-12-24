"""Slack Block Kit formatting and webhook delivery."""
from __future__ import annotations

import logging
from datetime import date

from . import net
from .normalize import Item
from .parser import Curated, Story

log = logging.getLogger(__name__)

SECTION_LIMIT = 2900   # Slack's hard limit is 3000 chars per section text
MAX_BLOCKS = 48        # Slack allows 50 per message


def esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def link(url: str, text: str) -> str:
    url = url.replace("<", "%3C").replace(">", "%3E").replace("|", "%7C")
    return f"<{url}|{esc(text).replace('|', '/')}>"


def _header(text: str) -> dict:
    return {"type": "header", "text": {"type": "plain_text", "text": text[:150], "emoji": True}}


def _context(text: str) -> dict:
    return {"type": "context", "elements": [{"type": "mrkdwn", "text": text[:3000]}]}


def _sections(title: str | None, lines: list[str], sep: str = "\n\n") -> list[dict]:
    """Pack lines into as few section blocks as fit under Slack's size limit."""
    blocks, buf = [], f"*{title}*" if title else ""
    for line in lines:
        cand = f"{buf}{sep if buf else ''}{line}"
        if len(cand) > SECTION_LIMIT and buf:
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": buf}})
            buf = line
        else:
            buf = cand
    if buf:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": buf[:3000]}})
    return blocks


def _outlets(story: Story, items: list[Item]) -> int:
    return len({items[i].source.lower() for i in story.idxs})


def _meta(story: Story, items: list[Item]) -> str:
    rep = items[story.idxs[0]]
    extra = _outlets(story, items) - 1
    more = f" · +{extra} more outlet{'s' if extra > 1 else ''}" if extra > 0 else ""
    return f"_{esc(rep.source)}{more}_"


def _story_line(story: Story, items: list[Item]) -> str:
    rep = items[story.idxs[0]]
    line = f"*{link(rep.url, story.headline or rep.title)}*\n{_meta(story, items)}"
    if story.why:
        line += f"\n{esc(story.why)}"
    return line


def _more_line(story: Story, items: list[Item]) -> str:
    rep = items[story.idxs[0]]
    tag = " _(update)_" if story.status == "UPDATE" else ""
    return f"• {link(rep.url, story.headline or rep.title)}{tag}  {_meta(story, items)}"


def build_digest(cfg: dict, curated: Curated, items: list[Item], prior: list[dict],
                 today: date, stats: dict) -> tuple[list[dict], str]:
    regions = cfg["regions"]
    by_ref = {p["ref"]: p for p in prior}
    blocks = [
        _header(f"{cfg['digest']['title']} · {today.strftime('%d %b %Y')}"),
        _context(f"{today.strftime('%A')} · {stats['scanned']} items scanned · "
                 f"{len(curated.stories)} {'story' if len(curated.stories) == 1 else 'stories'}"),
    ]
    if curated.summary:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": esc(curated.summary)}})
    blocks.append({"type": "divider"})

    if curated.acts:
        lines = []
        for idx, text in curated.acts:
            s = curated.story_for(idx)
            rep = items[s.idxs[0]]
            lines.append(f"• *{link(rep.url, s.headline or rep.title)}*\n   {esc(text)}")
        blocks += _sections(":pushpin: Worth acting on", lines, sep="\n")

    updates = [s for s in curated.stories if s.status == "UPDATE" and s.section != "more"]
    for role in ("primary", "secondary"):
        rows = [s for s in curated.stories if s.section == role and s.status != "UPDATE"]
        if rows:
            blocks += _sections(regions[role]["heading"], [_story_line(s, items) for s in rows])

    more = [s for s in curated.stories if s.section == "more"]
    if more:
        blocks += _sections("More", [_more_line(s, items) for s in more], sep="\n")

    if updates:
        lines = []
        for s in updates:
            line = _story_line(s, items)
            p = by_ref.get(s.prior_ref or "")
            if p:
                earlier = date.fromisoformat(p["date"]).strftime("%d %b")
                line += f"\n_Earlier ({earlier}): {esc(p['headline'])}_"
            lines.append(line)
        blocks += _sections(":arrows_counterclockwise: Updates to earlier stories", lines)

    if cfg["slack"]["footer"]:
        blocks += [{"type": "divider"}, _context(cfg["slack"]["footer"])]
    fallback = f"{cfg['digest']['title']}: {curated.summary or str(len(curated.stories)) + ' stories'}"
    return blocks, fallback


def uncurated_selection(cfg: dict, items: list[Item]) -> dict[str, list[Item]]:
    sl = cfg["slack"]
    limits = {"primary": sl["max_primary"] + sl["max_more"] // 2,
              "secondary": sl["max_secondary"] + sl["max_more"] // 2}
    return {r: [i for i in items if i.region == r][: limits[r]] for r in ("primary", "secondary")}


def build_uncurated(cfg: dict, items: list[Item], today: date, reason: str, stats: dict) -> tuple[list[dict], str]:
    """Used when the LLM call or parse fails: a plain grouped list, newest first."""
    sl, regions = cfg["slack"], cfg["regions"]
    blocks = [
        _header(f"{cfg['digest']['title']} · {today.strftime('%d %b %Y')}"),
        _context(f":warning: AI curation unavailable today ({esc(reason[:200])}). "
                 f"Uncurated list from {stats['scanned']} items scanned; duplicates and noise may remain."),
        {"type": "divider"},
    ]
    for role, rows in uncurated_selection(cfg, items).items():
        if rows:
            lines = [f"• {link(i.url, i.title)}  _{esc(i.source)}_" for i in rows]
            blocks += _sections(regions[role]["heading"], lines, sep="\n")
    return blocks, f"{cfg['digest']['title']} (uncurated): {len(items)} items"


def build_notice(cfg: dict, today: date, text: str) -> tuple[list[dict], str]:
    return ([_header(f"{cfg['digest']['title']} · {today.strftime('%d %b %Y')}"),
             {"type": "section", "text": {"type": "mrkdwn", "text": esc(text)}}],
            f"{cfg['digest']['title']}: {text}")


def post(webhook_url: str, blocks: list[dict], fallback: str) -> None:
    """Post to an Incoming Webhook, splitting into several messages if needed."""
    chunks = [blocks[i:i + MAX_BLOCKS] for i in range(0, len(blocks), MAX_BLOCKS)] or [[]]
    for n, chunk in enumerate(chunks, 1):
        payload = {"text": fallback if n == 1 else f"{fallback} (cont.)", "blocks": chunk,
                   "unfurl_links": False, "unfurl_media": False}
        resp = net.post_json(webhook_url, payload, timeout=30)
        if resp.text.strip() != "ok":
            raise RuntimeError(f"Slack webhook replied {resp.status}: {resp.text[:200]}")
    log.info("slack  posted %d block(s) in %d message(s)", len(blocks), len(chunks))
