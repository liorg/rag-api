"""Gemma through vLLM's OpenAI API. Temperature 0 everywhere."""
import json

import httpx

from . import settings


class LLMError(RuntimeError):
    """The model is down, timed out, or refused the request."""


class LLM:
    def __init__(self, seed):
        self.seed = seed
        self.http = httpx.Client(base_url=settings.LLM_URL, timeout=httpx.Timeout(settings.LLM_TIMEOUT, connect=5))

    def _body(self, messages, max_tokens, **kw):
        return {"model": settings.LLM_MODEL, "messages": messages, "max_tokens": max_tokens, "temperature": 0.0,
                "seed": self.seed, **kw}

    def chat(self, messages, max_tokens, schema=None, name="out"):
        kw = {"response_format": {"type": "json_schema",
                                  "json_schema": {"name": name, "schema": schema, "strict": True}}} if schema else {}
        try:
            r = self.http.post("/v1/chat/completions", json=self._body(messages, max_tokens, **kw))
        except httpx.HTTPError as e:
            raise LLMError(f"LLM: {type(e).__name__}") from e
        if r.status_code != 200:
            raise LLMError(f"LLM: HTTP {r.status_code} {r.text[:300]}")
        return (r.json()["choices"][0]["message"].get("content") or "").strip()

    def stream(self, messages, max_tokens):
        try:
            with self.http.stream("POST", "/v1/chat/completions",
                                  json=self._body(messages, max_tokens, stream=True)) as r:
                if r.status_code != 200:
                    r.read()
                    raise LLMError(f"LLM: HTTP {r.status_code} {r.text[:300]}")
                for line in r.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        return
                    ch = json.loads(data).get("choices") or []
                    t = ch[0].get("delta", {}).get("content") if ch else None
                    if t:
                        yield t
        except httpx.HTTPError as e:
            raise LLMError(f"LLM: {type(e).__name__}") from e

    def healthy(self):
        try:
            return self.http.get("/health", timeout=3).status_code == 200
        except httpx.HTTPError:
            return False
