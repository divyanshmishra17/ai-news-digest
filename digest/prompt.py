"""The curation prompt. Tune wording here; the output contract it describes is
enforced by parser.py, so change both together if you change the format."""
from __future__ import annotations

from datetime import date
from zoneinfo import ZoneInfo

from .normalize import Item

TEMPLATE = """\
You are the editor of "{title}", a daily {topic} news brief for {audience}.
Focus: {focus}
Today is {today}.

You get CANDIDATE ITEMS (format: idx | source | region hint | published | headline) and EARLIER STORIES we already covered (format: ref | date | headline).

Do this:
1. CLUSTER. Many outlets report the same underlying event in different words. Treat items as the same story when they describe the same announcement, ruling, deal, launch, filing, probe or report, even if headlines share few words or name different angles of it (for example a company and its parent, or a regulator and the firm it is probing). Merge each cluster into one row, and check MORE for stragglers that belong to a cluster above. List the best representative idx first (clearest headline, most authoritative outlet), then the others.
2. DROP. Leave out: {drop_guidance}
3. CLASSIFY each story as {pk} or {sk}. {classification_guidance}
4. RANK within each section. {ranking_guidance}
5. WHY. For every {pk} and {sk} row write one plain sentence (max 25 words) saying what changes and for whom: which businesses, sectors or obligations are affected. State facts from the item; do not speculate. Never describe the reader (no "advises professionals", "clients should", "requires legal review"). No hype, no repetition of the headline.
6. NEW or UPDATE. If a story is a new development in one of the EARLIER STORIES, label it "UPDATE <ref>" (for example UPDATE P4). Otherwise label it NEW. If an item only repeats an earlier story with nothing new, drop it.
7. ACT. Pick up to {max_act} stories a reader may need to act on. {act_guidance} If none qualify, write no ACT lines.

OUTPUT FORMAT. Plain text only. No JSON, no markdown, no bullets, no numbering, no commentary. Use exactly these lines in this order:
SUMMARY: <two sentences on the day's main themes>
ACT: <idx> | <what the reader should do or watch, max 20 words>
{pk}
<idxs> | <NEW or UPDATE Pn> | <headline, rewritten clearly, max 15 words> | <why it matters>
{sk}
<idxs> | <NEW or UPDATE Pn> | <headline> | <why it matters>
MORE
<idxs> | <NEW or UPDATE Pn> | <headline>
END

Rules:
- Headlines must name the specific actors: the regulator, court, ministry, state, company and country (MeitY not "Government", Delhi High Court and the parties not "a court", "India" when it is India). Do not generalise or add facts that are not in the source headlines.
- <idxs> is one or more numbers from CANDIDATE ITEMS separated by commas, for example 4,17,22. Use each number at most once in the whole output.
- Never use the | character inside your text.
- At most {max_primary} {pk} rows, {max_secondary} {sk} rows and {max_more} MORE rows. MORE holds the next most useful stories from either region, without a why.
- Everything not listed is dropped. Dropping noise is better than padding.
{extra}
Example of valid output:
SUMMARY: Regulators moved on deepfake labelling while two large compute deals were announced. Globally, a major copyright ruling went against a model developer.
ACT: 7 | Consultation on draft rules is open; comments due in 30 days.
{pk}
7,12,30 | NEW | Ministry publishes draft rules on labelling synthetic media | Creates labelling duties for platforms; clients hosting user content should assess exposure.
3 | UPDATE P2 | Data centre investment finalised after state approval | Confirms the deal reported last week and adds state incentives.
{sk}
21,25 | NEW | Court rules model training on news archive is not fair use | First appellate view on training data; strengthens publishers' hand in licensing talks.
MORE
44 | NEW | Startup raises Series B for legal research assistant
END

CANDIDATE ITEMS
{items}

EARLIER STORIES
{prior}
"""


def _fmt_date(d, tz) -> str:
    return d.astimezone(tz).strftime("%d %b %H:%M") if d else "unknown"


def build_prompt(cfg: dict, items: list[Item], prior: list[dict], today: date) -> str:
    tz = ZoneInfo(cfg["digest"]["timezone"])
    regions, dg, cur, sl = cfg["regions"], cfg["digest"], cfg["curation"], cfg["slack"]
    item_lines = "\n".join(
        f"{n} | {it.source} | {regions[it.region]['label']} | {_fmt_date(it.published, tz)} | "
        f"{it.title.replace('|', '/')}"
        for n, it in enumerate(items, 1)
    )
    prior_lines = "\n".join(
        f"{p['ref']} | {p['date']} | {p['headline'].replace('|', '/')}" for p in prior
    ) or "none"
    extra = cur["extra_instructions"].strip()
    return TEMPLATE.format(
        title=dg["title"], topic=dg["topic"], audience=dg["audience"], focus=dg["focus"].strip(),
        today=today.strftime("%A %d %B %Y"),
        pk=regions["primary"]["key"], sk=regions["secondary"]["key"],
        drop_guidance=cur["drop_guidance"].strip(),
        classification_guidance=cur["classification_guidance"].strip(),
        ranking_guidance=cur["ranking_guidance"].strip(),
        act_guidance=cur["act_guidance"].strip(),
        max_act=sl["max_act"], max_primary=sl["max_primary"],
        max_secondary=sl["max_secondary"], max_more=sl["max_more"],
        extra=f"- {extra}\n" if extra else "",
        items=item_lines, prior=prior_lines,
    )
