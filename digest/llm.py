"""The single LLM entry point. Switch provider with the LLM_PROVIDER env var
(github | gemini | anthropic | openai_compatible); override the model with LLM_MODEL. To add a provider,
add a branch to call_llm(). Nothing else in the code knows which LLM is used."""
from __future__ import annotations

import logging
import os
import re

from . import net

log = logging.getLogger(__name__)

DEFAULT_MODELS = {
    "github": "openai/gpt-4.1-mini",
    "gemini": "gemini-3.8-flash,gemini-3.5-flash-lite",
    "anthropic": "claude-haiku-5-5",
}


class LLMError(Exception):
    pass


def _key(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if not v:
        raise LLMError(f"{name} is not set (add it as a GitHub Actions secret)")
    return v


def _warn(msg: str) -> None:
    log.warning("llm    %s", msg)
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::warning::{msg}", flush=True)


def call_llm(prompt: str, *, temperature: float = 0.2, max_tokens: int = 16384) -> str:
    provider = os.environ.get("LLM_PROVIDER", "gemini").strip().lower()
    model = os.environ.get("LLM_MODEL", "").strip() or DEFAULT_MODELS.get(provider, "")
    log.info("llm    provider=%s model=%s prompt=%d chars", provider, model, len(prompt))
    try:
        if provider == "gemini":
            def gemini(m: str) -> dict:
                return net.post_json(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
                    {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                     "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens}},
                    headers={"x-goog-api-key": _key("GEMINI_API_KEY")},
                    timeout=180, attempts=4,
                ).json()
            # LLM_MODEL may list several models, best first: "gemini-3.5-flash,gemini-3.5-flash-lite".
            # On a retired model (404) or exhausted free quota (429) or outage, try the next.
            queue = [m.strip() for m in model.split(",") if m.strip()]
            resp, tried = None, []
            while queue:
                m = queue.pop(0)
                tried.append(m)
                try:
                    resp = gemini(m)
                    if len(tried) > 1:
                        _warn(f"Gemini model {tried[0]} failed; this run used {m}.")
                    break
                except net.HttpError as e:
                    if e.status not in (404, 429, 500, 503) or (not queue and e.status != 404):
                        raise
                    # Google names the replacement when it retires a model: follow it.
                    alt = re.search(r"use models/([\w.-]+)", e.body) if e.status == 404 else None
                    if alt and alt.group(1) not in tried + queue:
                        queue.insert(0, alt.group(1))
                        _warn(f"Gemini model {m} is retired; Google suggests {alt.group(1)}. "
                              f"Update LLM_MODEL in the workflow.")
                    if not queue:
                        raise
                    log.warning("llm    %s failed (HTTP %s); trying %s", m, e.status, queue[0])
            cands = resp.get("candidates") or []
            if not cands:
                raise LLMError(f"Gemini returned no candidates: {str(resp.get('promptFeedback', resp))[:300]}")
            parts = cands[0].get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            reason = cands[0].get("finishReason")
            if reason not in (None, "STOP"):
                log.warning("llm    Gemini finishReason=%s (output may be truncated)", reason)

        elif provider == "anthropic":
            resp = net.post_json(
                "https://api.anthropic.com/v1/messages",
                {"model": model, "max_tokens": max_tokens, "temperature": temperature,
                 "messages": [{"role": "user", "content": prompt}]},
                headers={"x-api-key": _key("ANTHROPIC_API_KEY"), "anthropic-version": "2023-06-01"},
                timeout=180, attempts=4,
            ).json()
            text = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
            if resp.get("stop_reason") == "max_tokens":
                log.warning("llm    Anthropic hit max_tokens (output may be truncated)")

        elif provider in ("github", "openai_compatible"):
            # OpenAI-style chat completions. "github" = GitHub Models, which in Actions
            # authenticates with the workflow's own GITHUB_TOKEN (needs `models: read`).
            # "openai_compatible" covers Groq, OpenRouter, OpenAI etc. via LLM_BASE_URL.
            if provider == "github":
                url = "https://models.github.ai/inference/chat/completions"
                token = _key("GITHUB_MODELS_TOKEN")
                max_tokens = min(max_tokens, 4000)  # free-tier output cap per request
            else:
                url = _key("LLM_BASE_URL").rstrip("/") + "/chat/completions"
                token = _key("LLM_API_KEY")
            resp = net.post_json(
                url,
                {"model": model, "temperature": temperature, "max_tokens": max_tokens,
                 "messages": [{"role": "user", "content": prompt}]},
                headers={"Authorization": f"Bearer {token}"},
                timeout=180, attempts=4,
            ).json()
            choices = resp.get("choices") or []
            if not choices:
                raise LLMError(f"no choices in response: {str(resp)[:300]}")
            text = choices[0].get("message", {}).get("content") or ""
            if choices[0].get("finish_reason") == "length":
                log.warning("llm    output hit max_tokens (may be truncated)")

        else:
            raise LLMError(f"unknown LLM_PROVIDER {provider!r}")
    except net.HttpError as e:
        raise LLMError(str(e)) from None

    if not text.strip():
        raise LLMError("LLM returned empty text")
    log.info("llm    response %d chars", len(text))
    return text
