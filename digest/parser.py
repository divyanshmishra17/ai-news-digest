"""Parser for the line-based curation format (see prompt.py). Deliberately
lenient: tolerates markdown, bullets, stray colons, missing labels and bad
indexes. Raises ParseError only if nothing usable comes back."""
from __future__ import annotations

import re
from dataclasses import dataclass, field


class ParseError(Exception):
    pass


@dataclass
class Story:
    idxs: list[int]               # 0-based indexes into the item list; first = representative
    status: str = "NEW"           # NEW | UPDATE
    prior_ref: str | None = None  # e.g. "P4" when status is UPDATE
    headline: str = ""
    why: str = ""
    section: str = "more"         # primary | secondary | more
    region: str | None = None     # primary | secondary (None for MORE until resolved)


@dataclass
class Curated:
    summary: str = ""
    acts: list[tuple[int, str]] = field(default_factory=list)  # (0-based idx, text)
    stories: list[Story] = field(default_factory=list)

    def story_for(self, idx: int) -> Story | None:
        return next((s for s in self.stories if idx in s.idxs), None)


_STATUS_RE = re.compile(r"^(NEW|UPDATE)\b[\s:]*(P\d+)?", re.I)
_PREFIX_RE = re.compile(r"^\s*(?:[-*•>]+|\d+[.)])\s+")


def _clean(line: str) -> str:
    line = line.replace("**", "").replace("__", "").replace("`", "").strip()
    line = _PREFIX_RE.sub("", line)
    return line.strip()


def _header(line: str) -> str:
    return re.sub(r"[#:*\s]", "", line).upper()


def parse_curation(text: str, n_items: int, primary_key: str, secondary_key: str) -> Curated:
    sections = {primary_key.upper(): "primary", secondary_key.upper(): "secondary", "MORE": "more"}
    out = Curated()
    current: str | None = None
    used: set[int] = set()

    def take_idxs(field_: str) -> list[int]:
        idxs = []
        for tok in re.findall(r"\d+", field_):
            i = int(tok) - 1
            if 0 <= i < n_items and i not in used:
                used.add(i)
                idxs.append(i)
        return idxs

    for raw in text.splitlines():
        line = _clean(raw)
        if not line or line.startswith("```"):
            continue
        head = _header(line)
        if head == "END":
            break
        if head in sections and "|" not in line:
            current = sections[head]
            continue
        upper = line.upper()
        if upper.startswith("SUMMARY"):
            out.summary = line.split(":", 1)[1].strip() if ":" in line else ""
            continue
        if upper.startswith("ACT"):
            body = line.split(":", 1)[1] if ":" in line else line[3:]
            parts = [p.strip() for p in body.split("|", 1)]
            m = re.search(r"\d+", parts[0])
            if m and len(parts) == 2 and parts[1]:
                i = int(m.group()) - 1
                if 0 <= i < n_items:
                    out.acts.append((i, parts[1]))
            continue
        if current is None or "|" not in line:
            continue  # stray prose: ignore

        parts = [p.strip() for p in line.split("|")]
        idxs = take_idxs(parts[0])
        if not idxs:
            continue
        rest = parts[1:]
        status, prior = "NEW", None
        if rest:
            m = _STATUS_RE.match(rest[0])
            if m:
                status = m.group(1).upper()
                prior = m.group(2).upper() if m.group(2) else None
                rest = rest[1:]
        headline = rest[0] if rest else ""
        why = " ".join(r for r in rest[1:] if r) if current != "more" else ""
        out.stories.append(Story(
            idxs=idxs, status=status,
            prior_ref=prior, headline=headline, why=why, section=current,
            region=None if current == "more" else current,
        ))

    if not out.stories:
        raise ParseError("no story rows found in LLM output")
    # Acts must point at a kept story.
    out.acts = [(i, t) for i, t in out.acts if out.story_for(i)]
    return out
