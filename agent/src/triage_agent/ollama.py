"""Run the agent on an open model served by Ollama, with no API key.

Set TRIAGE_MODEL to "ollama/<name>", e.g. "ollama/qwen3.5:9b". This client accepts the same
call the agent makes to Claude and returns the same block shapes, so the agent loop, prompts,
tools and evals are identical for both. Settings with no Ollama equivalent (effort, prompt
caching, server-side fallbacks, strict tool schemas) are ignored; the agent validates the
report itself.
"""

from __future__ import annotations

import itertools
import os
from dataclasses import dataclass
from typing import Any

import httpx

PREFIX = "ollama/"


@dataclass
class TextBlock:
    text: str
    type: str = "text"


@dataclass
class ToolUseBlock:
    id: str
    name: str
    input: dict[str, Any]
    type: str = "tool_use"


@dataclass
class Response:
    content: list[TextBlock | ToolUseBlock]
    stop_reason: str
    usage: dict[str, int]


def _to_ollama(system: list[dict[str, Any]], messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"role": "system", "content": "\n".join(b["text"] for b in system)}]
    tool_names: dict[str, str] = {}
    for message in messages:
        content = message["content"]
        if isinstance(content, str):
            out.append({"role": message["role"], "content": content})
        elif message["role"] == "assistant":
            calls = [b for b in content if b.type == "tool_use"]
            tool_names.update({b.id: b.name for b in calls})
            turn: dict[str, Any] = {
                "role": "assistant", "content": "".join(b.text for b in content if b.type == "text")}
            if calls:
                turn["tool_calls"] = [{"function": {"name": b.name, "arguments": b.input}} for b in calls]
            out.append(turn)
        else:
            for block in content:
                if block["type"] == "tool_result":
                    prefix = "Error: " if block.get("is_error") else ""
                    out.append({"role": "tool", "tool_name": tool_names.get(block["tool_use_id"], ""),
                                "content": prefix + block["content"]})
                else:
                    out.append({"role": "user", "content": block["text"]})
    return out


class OllamaClient:
    """Exposes `client.beta.messages.create(...)`, the one call the agent makes."""

    def __init__(self, host: str | None = None, transport: httpx.BaseTransport | None = None):
        host = host or os.getenv("OLLAMA_HOST") or "http://127.0.0.1:11434"
        # Small models on a CPU can take minutes per turn.
        self.http = httpx.Client(base_url=host, timeout=1800, transport=transport)
        self.num_ctx = int(os.getenv("OLLAMA_NUM_CTX", "16384"))
        self._ids = itertools.count(1)
        self.beta = self
        self.messages = self

    def create(self, *, model: str, max_tokens: int, system: list[dict[str, Any]],
               messages: list[dict[str, Any]], tools: list[dict[str, Any]], **_: Any) -> Response:
        reply = self.http.post("/api/chat", json={
            "model": model.removeprefix(PREFIX),
            "messages": _to_ollama(system, messages),
            "tools": [{"type": "function", "function": {
                "name": t["name"], "description": t["description"], "parameters": t["input_schema"],
            }} for t in tools],
            "stream": False,
            "think": False,
            "options": {"temperature": 0, "seed": 1, "num_ctx": self.num_ctx, "num_predict": max_tokens},
        })
        reply.raise_for_status()
        body = reply.json()
        message = body["message"]
        content: list[TextBlock | ToolUseBlock] = []
        if message.get("content"):
            content.append(TextBlock(message["content"]))
        for call in message.get("tool_calls") or []:
            fn = call["function"]
            content.append(ToolUseBlock(f"call_{next(self._ids)}", fn["name"], fn.get("arguments") or {}))
        if message.get("tool_calls"):
            stop = "tool_use"
        else:
            stop = "max_tokens" if body.get("done_reason") == "length" else "end_turn"
        usage = {"input_tokens": body.get("prompt_eval_count", 0), "output_tokens": body.get("eval_count", 0)}
        return Response(content, stop, usage)


def client_for(model: str) -> Any:
    """Ollama for "ollama/..." models, otherwise the Claude API."""
    if model.startswith(PREFIX):
        return OllamaClient()
    import anthropic

    return anthropic.Anthropic()
