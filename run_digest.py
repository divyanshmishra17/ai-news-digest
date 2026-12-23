#!/usr/bin/env python3
"""Daily digest pipeline. Usage:

  python run_digest.py --config config/ai.toml            # full run: fetch, curate, post, save state
  python run_digest.py --config config/ai.toml --dry-run  # print Slack JSON; no post, no state write
  python run_digest.py --dry-run --fixtures tests/fixtures --llm-response tests/fixtures/llm_output.txt
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from digest import filters, slack, state as st
from digest.config import load_config
from digest.fetch import build_provider, parse_rss
from digest.llm import call_llm
from digest.normalize import normalize, resolve_links
from digest.parser import parse_curation
from digest.prompt import build_prompt

log = logging.getLogger("digest")
IN_ACTIONS = os.environ.get("GITHUB_ACTIONS") == "true"


def annotate(level: str, msg: str) -> None:
    """Surface problems as GitHub Actions annotations (visible on the run page)."""
    if IN_ACTIONS:
        print(f"::{level}::{msg.replace(chr(10), ' ')}", flush=True)


def group(title: str, body: str) -> None:
    if IN_ACTIONS:
        print(f"::group::{title}\n{body}\n::endgroup::", flush=True)
    else:
        log.debug("%s\n%s", title, body)


def step_summary(lines: list[str]) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


def set_output(name: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{name}={value}\n")


def load_fixtures(directory: str):
    """Offline testing: <dir>/primary*.xml and <dir>/secondary*.xml are saved RSS feeds."""
    raw = []
    for p in sorted(Path(directory).glob("*.xml")):
        region = "primary" if p.name.startswith("primary") else "secondary"
        raw += parse_rss(p.read_bytes(), region=region, query_name=f"fixture:{p.stem}")
    return raw, []


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=os.environ.get("DIGEST_CONFIG", "config/ai.toml"))
    ap.add_argument("--dry-run", action="store_true", help="print Slack payload; do not post or save state")
    ap.add_argument("--no-llm", action="store_true", help="skip curation; post the uncurated list")
    ap.add_argument("--fixtures", help="read RSS from this directory instead of the network")
    ap.add_argument("--llm-response", help="use this file as the LLM output (prompt/parser tuning)")
    ap.add_argument("--print-prompt", action="store_true")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")

    cfg = load_config(args.config)
    tz = ZoneInfo(cfg["digest"]["timezone"])
    today = datetime.now(tz).date()
    state_path = cfg["digest"]["state_file"]
    set_output("state_file", state_path)
    state = st.load(state_path)
    pk, sk = cfg["regions"]["primary"]["key"], cfg["regions"]["secondary"]["key"]

    webhook = os.environ.get(cfg["slack"]["webhook_env"], "").strip()
    if not webhook and not args.dry_run:
        log.error("%s is not set. Add it as a repository secret.", cfg["slack"]["webhook_env"])
        annotate("error", f"Missing secret {cfg['slack']['webhook_env']}")
        return 1

    def deliver(blocks, fallback) -> None:
        if args.dry_run:
            print(json.dumps({"text": fallback, "blocks": blocks}, indent=2, ensure_ascii=False))
        else:
            slack.post(webhook, blocks, fallback)

    # 1. Fetch
    raw, fetch_errors = load_fixtures(args.fixtures) if args.fixtures else build_provider(cfg).fetch()
    for e in fetch_errors:
        annotate("warning", f"Fetch failed: {e}")
    if not raw:
        msg = "No items could be fetched today. " + ("; ".join(fetch_errors)[:500] or "All feeds were empty.")
        log.error(msg)
        annotate("error", msg)
        try:
            deliver(*slack.build_notice(cfg, today, f":warning: Digest failed: {msg}"))
        except Exception as e:  # noqa: BLE001
            log.error("could not post failure notice: %s", e)
        return 1

    # 2-4. Normalize, pre-filter, dedup, cap, resolve
    items = [normalize(r, cfg) for r in raw]
    items, drops = filters.prefilter(items, cfg)
    items = filters.dedupe_batch(items)
    n_filtered = len(items)
    items = filters.drop_seen(items, state["seen"])
    n_new = len(items)
    items = filters.cap(items, cfg["digest"]["max_items_to_llm"], cfg["digest"]["primary_share"])
    if not args.fixtures:
        resolve_links(items, cfg)
    items = filters.drop_seen_urls(items, state["seen"])
    log.info("filter %d fetched -> %d after pre-filter %s -> %d new -> %d to curate",
             len(raw), n_filtered, dict(drops), n_new, len(items))
    stats = {"scanned": len(raw)}

    if not items:
        log.info("nothing new today")
        if cfg["digest"]["post_when_empty"]:
            deliver(*slack.build_notice(cfg, today, "No significant new stories since the last digest."))
        if not args.dry_run:
            st.prune(state, today, cfg["digest"]["memory_days"])
            state["last_run"] = datetime.now(tz).isoformat(timespec="seconds")
            st.save(state_path, state)
        return 0

    # 5. LLM curation (one call), with fallback
    prior = st.prior_stories(state, cfg["digest"]["max_prior_stories_in_prompt"])
    curated, degraded = None, None
    if args.no_llm:
        degraded = "curation disabled for this run"
    else:
        prompt = build_prompt(cfg, items, prior, today)
        if args.print_prompt:
            print(prompt)
        try:
            text = Path(args.llm_response).read_text("utf-8") if args.llm_response else call_llm(prompt)
            group("LLM raw output", text)
            curated = parse_curation(text, len(items), pk, sk)
            for s in curated.stories:
                s.idxs = filters.order_cluster(s.idxs, items, cfg["sources"]["preferred"])
                s.region = s.region or items[s.idxs[0]].region
            log.info("curate %d stories (%d %s, %d %s, %d more), %d to act on, %d updates",
                     len(curated.stories),
                     sum(s.section == "primary" for s in curated.stories), pk,
                     sum(s.section == "secondary" for s in curated.stories), sk,
                     sum(s.section == "more" for s in curated.stories),
                     len(curated.acts), sum(s.status == "UPDATE" for s in curated.stories))
        except Exception as e:  # noqa: BLE001 - any LLM/parse failure falls back
            degraded = f"{type(e).__name__}: {e}"
            log.error("curation failed, falling back to uncurated list: %s", degraded)
            annotate("warning", f"Curation failed; posted uncurated list. {degraded}")

    # 6. Format
    if curated:
        blocks, fallback = slack.build_digest(cfg, curated, items, prior, today, stats)
    else:
        blocks, fallback = slack.build_uncurated(cfg, items, today, degraded or "unknown", stats)

    # 7. Post, then update state. If posting fails, state is untouched so tomorrow retries.
    deliver(blocks, fallback)
    if args.dry_run:
        log.info("dry run: not posting, state not written")
        return 0
    st.mark_seen(state, items, today)
    if curated:
        st.remember_stories(state, curated, items, cfg["regions"], prior, today)
    st.prune(state, today, cfg["digest"]["memory_days"])
    state["last_run"] = datetime.now(tz).isoformat(timespec="seconds")
    st.save(state_path, state)

    step_summary([f"### {cfg['digest']['title']} · {today}",
                  f"- Fetched {len(raw)} · after filters {n_filtered} · new {n_new} · curated {len(items)}",
                  f"- Posted {len(curated.stories) if curated else 'uncurated'} stories",
                  f"- Fetch errors: {len(fetch_errors)}" + (f" · Degraded: {degraded}" if degraded else "")])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001 - last-resort: make the Actions run go red with a clear message
        logging.getLogger("digest").exception("fatal: %s", e)
        annotate("error", f"Digest run failed: {e}")
        sys.exit(1)
