"""The single LLM entry point. Switch provider with the LLM_PROVIDER env var
(gemini | anthropic); override the model with LLM_MODEL. To add a provider,
add a branch to call_llm(). Nothing else in the code knows which LLM is used."""
from __future__ import annotations

import logging
import os

from . import net

log = logging.getLogger(__name__)

DEFAULT_MODELS = {
    "gemini": "gemini-2.5-flash",
    "anthropic": "claude-haiku-5-5",
}


class LLMError(Exception):
    pass


def _key(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if not v:
        raise LLMError(f"{name} is not set (add it as a GitHub Actions secret)")
    return v


def call_llm(prompt: str, *, temperature: float = 0.2, max_tokens: int = 16384) -> str:
    provider = os.environ.get("LLM_PROVIDER", "gemini").strip().lower()
    model = os.environ.get("LLM_MODEL", "").strip() or DEFAULT_MODELS.get(provider, "")
    log.info("llm    provider=%s model=%s prompt=%d chars", provider, model, len(prompt))
    try:
        if provider == "gemini":
            resp = net.post_json(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                 "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens}},
                headers={"x-goog-api-key": _key("GEMINI_API_KEY")},
                timeout=180, attempts=4,
            ).json()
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

        else:
            raise LLMError(f"unknown LLM_PROVIDER {provider!r}")
    except net.HttpError as e:
        raise LLMError(str(e)) from None

    if not text.strip():
        raise LLMError("LLM returned empty text")
    log.info("llm    response %d chars", len(text))
    return text
