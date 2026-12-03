"""A scripted stand-in for the Anthropic client, so tests need no network or API key."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Text:
    text: str
    type: str = "text"


@dataclass
class ToolUse:
    id: str
    name: str
    input: dict[str, Any]
    type: str = "tool_use"


@dataclass
class Response:
    content: list[Any]
    stop_reason: str = "tool_use"
    usage: dict[str, int] = field(default_factory=dict)


class FakeMessages:
    def __init__(self, responses: list[Response]):
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Response:
        # Copy messages: the agent keeps appending to the same list.
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        if not self.responses:
            raise AssertionError("agent made more API calls than scripted")
        return self.responses.pop(0)


class FakeClient:
    def __init__(self, responses: list[Response]):
        self.messages_api = FakeMessages(responses)
        self.beta = type("Beta", (), {"messages": self.messages_api})()

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self.messages_api.calls
