"""OpenAI-compatible chat client with hard timeouts (NFR-4) and thinking-block handling.

Model: llama3.2:3b (no thinking mode). The Qwen3-era "thinking" notes below are kept for context in case
a thinking model is swapped back in (see DECISIONS.md):
  * `/no_think` alone does not stop an OpenAI endpoint from thinking: `content` came back empty.
  * `reasoning_effort: "none"` does stop it; every call also uses JSON mode.
Any `<think>...</think>` block is stripped before parsing. A server that rejects an optional field gets
one retry without the optional fields, and the client remembers that.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass

import httpx

from .config import Settings

THINK_RE = re.compile(r"<think>.*?(</think>|$)", re.DOTALL | re.IGNORECASE)


class LLMUnavailable(RuntimeError):
    """The model server could not be reached, errored, or timed out."""


@dataclass
class LLMReply:
    text: str          # cleaned text (thinking stripped)
    raw: str           # raw model content
    ms: float
    prompt_chars: int


def strip_thinking(text: str) -> str:
    return THINK_RE.sub("", text or "").strip()


def extract_json(text: str) -> dict | None:
    """Find the first balanced JSON object in text (handles code fences and chatter around it)."""
    t = strip_thinking(text)
    t = re.sub(r"^```(?:json)?|```$", "", t.strip(), flags=re.MULTILINE).strip()
    try:
        v = json.loads(t)
        return v if isinstance(v, dict) else ({"actions": v} if isinstance(v, list) else None)
    except Exception:
        pass
    start = t.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(t)):
            c = t[i]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
            elif c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    try:
                        v = json.loads(t[start:i + 1])
                        return v if isinstance(v, dict) else None
                    except Exception:
                        break
        start = t.find("{", start + 1)
    return None


class LLMClient:
    def __init__(self, settings: Settings):
        self.s = settings
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(settings.llm_timeout_s, connect=5.0))
        self._json_mode_supported = settings.llm_json_mode
        self._effort = settings.llm_reasoning_effort if settings.llm_disable_thinking else ""

    async def aclose(self) -> None:
        await self._client.aclose()

    async def chat(self, messages: list[dict], *, temperature: float = 0.0, max_tokens: int = 300,
                   json_mode: bool = False) -> LLMReply:
        msgs = [dict(m) for m in messages]
        if self.s.llm_disable_thinking and not self._effort and msgs and msgs[-1]["role"] == "user":
            msgs[-1]["content"] = msgs[-1]["content"] + "\n/no_think"
        body: dict = {"model": self.s.llm_model, "messages": msgs, "temperature": temperature,
                      "max_tokens": max_tokens, "stream": False}
        if json_mode and self._json_mode_supported:
            body["response_format"] = {"type": "json_object"}
        if self._effort:
            body["reasoning_effort"] = self._effort
        headers = {"Authorization": f"Bearer {self.s.llm_api_key}", "Content-Type": "application/json"}
        url = f"{self.s.llm_base_url}/chat/completions"
        t0 = time.perf_counter()
        try:
            r = await self._client.post(url, json=body, headers=headers)
            if r.status_code == 400 and ("response_format" in body or "reasoning_effort" in body):
                # An optional field was rejected: drop both, retry once, and remember.
                if body.pop("reasoning_effort", None):
                    self._effort = ""
                if body.pop("response_format", None):
                    self._json_mode_supported = False
                r = await self._client.post(url, json=body, headers=headers)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            raise LLMUnavailable(f"model call failed: {type(e).__name__}") from e
        ms = (time.perf_counter() - t0) * 1000
        if r.status_code >= 400:
            raise LLMUnavailable(f"model server returned HTTP {r.status_code}")
        try:
            data = r.json()
            raw = data["choices"][0]["message"].get("content") or ""
        except Exception as e:
            raise LLMUnavailable("model server returned an unreadable response") from e
        return LLMReply(text=strip_thinking(raw), raw=raw, ms=ms, prompt_chars=sum(len(m["content"]) for m in msgs))
