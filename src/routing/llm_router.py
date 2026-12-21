"""LiteLLM router with a local/public switch. Public mode redacts PII and yields a receipt."""
from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from src.ingestion.pii_scrubber import redaction_receipt, scrub

MODES = ("local", "public")
# deliberately low: prompts are mostly digits, which tokenize into many short tokens
CHARS_PER_TOKEN = 1.5


class RouterError(RuntimeError):
    pass


@dataclass
class PreparedRequest:
    mode: str
    alias: str
    model: str
    messages: list[dict[str, str]]
    receipt: dict | None  # set only in public mode


@dataclass
class LLMResult:
    text: str
    model: str
    latency_ms: int


class LLMRouter:
    def __init__(self, mode: str, models_cfg: dict[str, Any],
                 completion_fn: Callable[..., Any] | None = None):
        if mode not in MODES:
            raise RouterError(f"invalid mode {mode!r}; expected one of {MODES}")
        self.mode = mode
        self.cfg = models_cfg
        self.alias = models_cfg["modes"][mode]["alias"]
        self.spec = models_cfg["aliases"][self.alias]
        self._completion = completion_fn

    @property
    def model(self) -> str:
        return self.spec["model"]

    def prepare(self, messages: list[dict[str, str]]) -> PreparedRequest:
        """Public mode: mask PII in every outbound message and build the Redaction Receipt."""
        if self.cfg["modes"][self.mode].get("requires_redaction"):
            counts: dict[str, int] = {}
            clean = []
            for m in messages:
                r = scrub(m["content"])
                clean.append({**m, "content": r.text})
                for k, v in r.counts.items():
                    counts[k] = counts.get(k, 0) + v
            receipt = redaction_receipt(clean, f"{self.alias} ({self.model})", counts)
            return PreparedRequest(self.mode, self.alias, self.model, clean, receipt)
        return PreparedRequest(self.mode, self.alias, self.model, list(messages), None)

    def complete(self, prep: PreparedRequest) -> LLMResult:
        kwargs: dict[str, Any] = {
            "model": self.model, "messages": prep.messages,
            "max_tokens": self.spec.get("max_tokens", 1024),
        }
        if "temperature" in self.spec:  # some models (Gemini 3.x) reject the parameter
            kwargs["temperature"] = self.spec["temperature"]
        if num_ctx := self.spec.get("num_ctx"):
            # Ollama silently truncates an oversized prompt, dropping the instructions: refuse instead
            needed = int(sum(len(m["content"]) for m in prep.messages) / CHARS_PER_TOKEN)
            room = num_ctx - kwargs["max_tokens"]
            if needed > room:
                raise RouterError(f"prompt too large for the {self.mode} model (about {needed} tokens, "
                                  f"room for {room}); ask about fewer years or boxes")
            kwargs["num_ctx"] = num_ctx
        if key_env := self.spec.get("api_key_env"):
            key = os.getenv(key_env)
            if not key:
                raise RouterError(f"{key_env} is not set (required for public mode); see .env.example")
            kwargs["api_key"] = key
        if base_env := self.spec.get("api_base_env"):
            kwargs["api_base"] = os.getenv(base_env, self.spec.get("api_base_default"))
        fn = self._completion
        if fn is None:
            import litellm

            litellm.suppress_debug_info = True
            fn = litellm.completion
        t0 = time.perf_counter()
        try:
            resp = fn(**kwargs)
        except Exception as exc:
            raise RouterError(f"{self.mode} LLM call failed: {type(exc).__name__}: {exc}") from exc
        ms = int((time.perf_counter() - t0) * 1000)
        return LLMResult(resp.choices[0].message.content or "", self.model, ms)
