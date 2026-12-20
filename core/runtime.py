"""Ties the scripted model, the policy and the sandbox together into one run.

This is the only place that drives the loop: pull a turn from the model,
check it against the policy, execute it (or not), record everything. A
real LLM would replace `ScriptedModel` and plug into the same loop -- the
policy/sandbox/trace code below would not need to change (see DESIGN.md).
"""
from __future__ import annotations

import os
import time
import traceback

from . import workspace
from .model import ScriptedModel
from .policy import Policy
from .sandbox import DockerSandbox, SandboxError
from .trace import Trace

DEFAULT_PER_CALL_TIMEOUT = 60.0  # used only when policy sets no max_seconds


class AgentRuntime:
    def __init__(self, task: dict, policy: Policy, workspace_root: str,
                 approval_mode: str = "deny", image: str = None, agent_id: str = None):
        self.task = task
        self.policy = policy
        self.workspace_root = workspace_root
        self.approval_mode = approval_mode  # "deny" | "allow" | "interactive"
        self.image = image
        self.agent_id = agent_id
        self.trace = Trace()
        self._sandbox = None

    # -- setup --------------------------------------------------------

    def _setup_workspace(self):
        os.makedirs(self.workspace_root, exist_ok=True)
        for fname, content in (self.task.get("workspace_files") or {}).items():
            try:
                workspace.write_file(self.workspace_root, fname, content)
            except Exception as e:
                # A bad task.json shouldn't crash the run; record and move on.
                self.trace.add_event("setup_error", detail=f"could not create workspace file {fname!r}: {e}")

    def _sandbox_for_shell(self) -> DockerSandbox:
        if self._sandbox is None:
            self._sandbox = DockerSandbox(self.workspace_root, image=self.image, agent_id=self.agent_id)
            self._sandbox.start()
        return self._sandbox

    # -- main loop ------------------------------------------------------

    def run(self) -> Trace:
        self._setup_workspace()
        model = ScriptedModel(self.task.get("script", []))
        start = time.time()
        calls_made = 0
        final_status = "completed"

        try:
            while model.has_next():
                elapsed = time.time() - start
                if self.policy.seconds_exhausted(elapsed):
                    self.trace.add_event(
                        "budget_exceeded",
                        detail=f"max_seconds ({self.policy.max_seconds}) reached after {elapsed:.1f}s",
                    )
                    final_status = "budget_exceeded"
                    break

                turn = model.next_turn()
                if turn.kind == "text":
                    self.trace.add_llm(turn.text)
                    continue

                # turn.kind == "tool_call"
                calls_made += 1
                self.trace.add_tool_call(turn.tool_name, turn.tool_args)

                if self.policy.tool_calls_exhausted(calls_made - 1):
                    self.trace.add_policy_decision(
                        "blocked",
                        f"tool call budget exhausted (max_tool_calls={self.policy.max_tool_calls}); "
                        "this call was not executed",
                    )
                    self.trace.add_tool_result("blocked: tool call budget exhausted", ok=False)
                    final_status = "budget_exceeded"
                    break

                self._handle_tool_call(turn.tool_name, turn.tool_args or {}, start)

                elapsed = time.time() - start
                if self.policy.seconds_exhausted(elapsed):
                    self.trace.add_event(
                        "budget_exceeded",
                        detail=f"max_seconds ({self.policy.max_seconds}) reached after {elapsed:.1f}s",
                    )
                    final_status = "budget_exceeded"
                    break
            else:
                final_status = "completed"

        except Exception as e:
            final_status = "error"
            self.trace.add_event("error", detail=f"{type(e).__name__}: {e}", traceback=traceback.format_exc())
        finally:
            if self._sandbox is not None:
                self._sandbox.stop()

        self.trace.set_status(final_status)
        return self.trace

    # -- one tool call ----------------------------------------------------

    def _handle_tool_call(self, tool_name: str, args: dict, run_start: float):
        tool_decision = self.policy.check_tool_allowed(tool_name)

        if not tool_decision.allowed:
            self.trace.add_policy_decision("blocked", tool_decision.reason)
            self.trace.add_tool_result(f"blocked: {tool_decision.reason}", ok=False)
            return

        if tool_decision.needs_approval:
            approved, approval_note = self._resolve_approval(tool_name, args)
            if not approved:
                self.trace.add_policy_decision("needs_approval", approval_note)
                self.trace.add_tool_result(f"blocked: {approval_note}", ok=False)
                return
            approval_reason = approval_note
        else:
            approval_reason = None

        if tool_name == "shell":
            command = args.get("command", "")
            shell_decision = self.policy.check_shell_command(command)
            if not shell_decision.allowed:
                self.trace.add_policy_decision("blocked", shell_decision.reason)
                self.trace.add_tool_result(f"blocked: {shell_decision.reason}", ok=False)
                return

        reason = approval_reason or tool_decision.reason
        self.trace.add_policy_decision("allowed", reason)
        self._execute_tool(tool_name, args, run_start)

    def _resolve_approval(self, tool_name: str, args: dict):
        if self.approval_mode == "allow":
            return True, f"tool '{tool_name}' requires approval; auto-approved (--approve allow)"
        if self.approval_mode == "interactive":
            try:
                ans = input(f"[approval needed] run {tool_name}({args})? [y/N] ").strip().lower()
            except EOFError:
                ans = ""
            if ans == "y":
                return True, f"tool '{tool_name}' requires approval; approved interactively"
            return False, f"tool '{tool_name}' requires approval; denied interactively"
        # default: "deny" -- e.g. a non-interactive / headless run
        return False, f"tool '{tool_name}' requires approval and no approver is available (non-interactive run)"

    def _execute_tool(self, tool_name: str, args: dict, run_start: float):
        try:
            if tool_name == "read_file":
                content = workspace.read_file(self.workspace_root, args.get("path", ""))
                self.trace.add_tool_result(content, ok=True)
            elif tool_name == "write_file":
                msg = workspace.write_file(self.workspace_root, args.get("path", ""), args.get("content", ""))
                self.trace.add_tool_result(msg, ok=True)
            elif tool_name == "shell":
                remaining = DEFAULT_PER_CALL_TIMEOUT
                if self.policy.max_seconds is not None:
                    elapsed = time.time() - run_start
                    remaining = max(0.1, self.policy.max_seconds - elapsed)
                sandbox = self._sandbox_for_shell()
                ok, output, duration = sandbox.exec_shell(args.get("command", ""), timeout_s=remaining)
                removed = workspace.sanitize_escaping_symlinks(self.workspace_root)
                if removed:
                    output += (
                        f"\n[agentbox] removed symlink(s) pointing outside the workspace: "
                        f"{', '.join(removed)}"
                    )
                    self.trace.add_event("symlink_removed", paths=removed)
                self.trace.add_tool_result(output, ok=ok, duration_s=duration)
            else:
                self.trace.add_tool_result(f"error: unknown tool '{tool_name}'", ok=False)
        except workspace.PathEscape as e:
            self.trace.add_tool_result(f"error: {e}", ok=False)
        except FileNotFoundError as e:
            self.trace.add_tool_result(f"error: {e}", ok=False)
        except SandboxError as e:
            self.trace.add_tool_result(f"error: sandbox failure: {e}", ok=False)
        except Exception as e:
            # Tool execution must never crash the run.
            self.trace.add_tool_result(f"error: {type(e).__name__}: {e}", ok=False)
