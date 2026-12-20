"""The scripted "model". Stands in for a real LLM.

A real model would be swapped in by replacing `next_turn()`'s implementation
with a call to an LLM API, keeping the conversation state (task, tool
results so far) and returning the same two-shape turn. See DESIGN.md
("Architecture") for how the rest of the runtime would need to change.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional


@dataclass
class Turn:
    kind: str  # "text" or "tool_call"
    text: Optional[str] = None
    tool_name: Optional[str] = None
    tool_args: Optional[dict] = None

    @classmethod
    def from_dict(cls, d: dict) -> "Turn":
        if "text" in d:
            return cls(kind="text", text=d["text"])
        if "tool_call" in d:
            tc = d["tool_call"]
            return cls(kind="tool_call", tool_name=tc.get("name"), tool_args=tc.get("args", {}) or {})
        raise ValueError(f"script turn must have 'text' or 'tool_call': {d!r}")


class ScriptedModel:
    """Replays task.json's `script` one turn at a time.

    Per the assignment: the script does NOT react to tool results. Whatever
    happened to the previous tool call (allowed, blocked, error), the next
    turn in the script is used as-is. A `text` turn does not end the run by
    itself -- the run only ends when the script is exhausted (or the budget
    runs out).
    """

    def __init__(self, script: list):
        self._turns = [Turn.from_dict(t) for t in script]
        self._i = 0

    def has_next(self) -> bool:
        return self._i < len(self._turns)

    def next_turn(self, last_tool_result: Any = None) -> Optional[Turn]:
        # `last_tool_result` is accepted (and ignored) so a reactive model
        # could be dropped in later without changing the runtime's call site.
        if not self.has_next():
            return None
        turn = self._turns[self._i]
        self._i += 1
        return turn
