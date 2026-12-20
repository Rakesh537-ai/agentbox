"""Trace recording.

Every step of a run -- the model's output, each tool call, the policy
decision for it, and the tool result -- is appended here in order. The
trace is the thing a human (or a grader) reads afterwards to answer
"why did the agent do what it did".
"""
from __future__ import annotations

import json
import time
from typing import Any, Optional


class Trace:
    def __init__(self):
        self.steps: list[dict] = []
        self.status: str = "running"
        self._step_no = 0
        self.started_at = time.time()
        self.meta: dict = {}

    def _next_step(self) -> int:
        self._step_no += 1
        return self._step_no

    def add_llm(self, text: str) -> int:
        n = self._next_step()
        self.steps.append({"step": n, "type": "llm", "output": text})
        return n

    def add_tool_call(self, tool: str, args: dict) -> int:
        n = self._next_step()
        self.steps.append({"step": n, "type": "tool_call", "tool": tool, "args": args})
        return n

    def add_policy_decision(self, decision: str, reason: str) -> int:
        n = self._next_step()
        self.steps.append({"step": n, "type": "policy_decision", "decision": decision, "reason": reason})
        return n

    def add_tool_result(self, result: str, ok: bool = True, duration_s: Optional[float] = None) -> int:
        n = self._next_step()
        step = {"step": n, "type": "tool_result", "result": result, "ok": ok}
        if duration_s is not None:
            step["duration_s"] = round(duration_s, 3)
        self.steps.append(step)
        return n

    def add_event(self, event: str, **kwargs) -> int:
        """Extra, non-required step type for things like budget/approval notes."""
        n = self._next_step()
        step = {"step": n, "type": "event", "event": event}
        step.update(kwargs)
        self.steps.append(step)
        return n

    def set_status(self, status: str):
        self.status = status

    def to_dict(self) -> dict:
        d = {"status": self.status, "steps": self.steps}
        if self.meta:
            d["meta"] = self.meta
        return d

    def write(self, path: str):
        with open(path, "w") as f:
            json.dump(self.to_dict(), f, indent=2)

    def dumps(self) -> str:
        return json.dumps(self.to_dict())
