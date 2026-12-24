"""Load and validate the topic config (TOML, read with the stdlib tomllib)."""
from __future__ import annotations

import tomllib
from pathlib import Path

REQUIRED = {
    "digest": ["title", "topic", "audience", "focus", "timezone", "state_file"],
    "regions": ["primary", "secondary"],
    "fetch": ["provider", "queries", "editions"],
    "filters": [],
    "slack": ["webhook_env"],
    "curation": ["ranking_guidance", "drop_guidance"],
}

DEFAULTS = {
    "digest": {"memory_days": 14, "max_items_to_llm": 80, "primary_share": 0.6,
               "post_when_empty": True, "max_prior_stories_in_prompt": 60},
    "fetch": {"lookback": "1d", "timeout_seconds": 20, "resolve_urls": True,
              "max_resolve": 120, "resolve_workers": 4,
              "resolve_per_story": 3},
    "filters": {"source_blocklist": [], "title_blocklist_patterns": [],
                "topic_patterns": [], "offtopic_patterns": [], "max_age_hours": 48,
                "max_url_age_days": 45, "min_title_words": 4},
    "slack": {"max_primary": 6, "max_secondary": 5, "max_more": 12, "max_act": 3,
              "footer": ""},
    "sources": {"preferred": []},
    "curation": {"classification_guidance": "", "act_guidance": "",
                 "extra_instructions": ""},
}


class ConfigError(Exception):
    pass


def load_config(path: str | Path) -> dict:
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    for section, keys in REQUIRED.items():
        if section not in cfg:
            raise ConfigError(f"{path}: missing [{section}] section")
        for k in keys:
            if k not in cfg[section]:
                raise ConfigError(f"{path}: missing '{k}' in [{section}]")
    for section, defaults in DEFAULTS.items():
        cfg.setdefault(section, {})
        for k, v in defaults.items():
            cfg[section].setdefault(k, v)
    for role in ("primary", "secondary"):
        r = cfg["regions"][role]
        for k in ("key", "label", "heading"):
            if k not in r:
                raise ConfigError(f"{path}: missing '{k}' in [regions.{role}]")
        r["key"] = r["key"].upper()
        r.setdefault("source_hints", [])
        r.setdefault("domain_suffixes", [])
    if not cfg["fetch"]["queries"]:
        raise ConfigError(f"{path}: [fetch] needs at least one [[fetch.queries]]")
    for q in cfg["fetch"]["queries"]:
        if q.get("region") not in ("primary", "secondary"):
            raise ConfigError(f"query {q.get('name')!r}: region must be 'primary' or 'secondary'")
        if q.get("edition") not in cfg["fetch"]["editions"]:
            raise ConfigError(f"query {q.get('name')!r}: unknown edition {q.get('edition')!r}")
    return cfg
