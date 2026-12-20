"""Policy loading and enforcement.

The policy is the only place that decides whether a tool call is allowed.
It is checked in code, at the moment each tool call is about to run
(see core/runtime.py). Nothing here trusts the model's text output.
"""
from __future__ import annotations

import shlex
from dataclasses import dataclass, field
from typing import Optional

import yaml

# Shell tokens that start a *new* command in the string passed to `sh -c`.
# We re-check the command-allowlist after each of these, because the shell
# tool runs the whole string through a real shell: "ls; cat x" is two
# commands even though it is one `shell` tool call.
_COMMAND_SEPARATORS = {";", "&&", "||", "|", "&"}
# Tokens/constructs that let a command "hide" inside another and that we
# do not attempt to parse into sub-commands. We block them outright instead.
_DANGEROUS_SUBSTRINGS = ["$(", "`", "${", "<(", ">(" ]


class PolicyError(Exception):
    pass


def _space_out_metacharacters(command: str) -> str:
    """Insert spaces around shell metacharacters (; & | and && ||) that are
    not inside quotes, so that e.g. "cat x;rm y" (no space before ';') still
    tokenizes as separate commands instead of shlex gluing "x;rm" together
    as one argument and silently skipping the allowlist check on "rm"."""
    out = []
    i, n = 0, len(command)
    in_single = in_double = False
    while i < n:
        c = command[i]
        if in_single:
            out.append(c)
            in_single = c != "'"
            i += 1
            continue
        if in_double:
            out.append(c)
            if c == '"':
                in_double = False
            i += 1
            continue
        if c == "'":
            in_single = True
            out.append(c)
            i += 1
            continue
        if c == '"':
            in_double = True
            out.append(c)
            i += 1
            continue
        if c == "&" and i + 1 < n and command[i + 1] == "&":
            out.append(" && ")
            i += 2
            continue
        if c == "&" and out and out[-1] == ">":
            # fd-duplication redirection like "2>&1" / ">&2", not the
            # background/separator operator -- leave it attached.
            out.append(c)
            i += 1
            continue
        if c == "|" and i + 1 < n and command[i + 1] == "|":
            out.append(" || ")
            i += 2
            continue
        if c in ";|&\n":
            out.append(" " + (c if c != "\n" else ";") + " ")
            i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


@dataclass
class Decision:
    allowed: bool
    reason: str
    needs_approval: bool = False


@dataclass
class Policy:
    allowed_tools: set
    allowed_commands: Optional[list]
    require_approval: set
    max_tool_calls: Optional[int]
    max_seconds: Optional[int]
    raw: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: str) -> "Policy":
        with open(path, "r") as f:
            data = yaml.safe_load(f) or {}
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict) -> "Policy":
        tools = data.get("tools", {}) or {}
        allowed_tools = set(tools.get("allowed", ["read_file", "write_file", "shell"]))
        shell_cfg = tools.get("shell", {}) or {}
        allowed_commands = shell_cfg.get("allowed_commands")  # None means "no allowlist configured"
        require_approval = set(tools.get("require_approval", []) or [])

        budget = data.get("budget", {}) or {}
        max_tool_calls = budget.get("max_tool_calls")
        max_seconds = budget.get("max_seconds")

        return cls(
            allowed_tools=allowed_tools,
            allowed_commands=allowed_commands,
            require_approval=require_approval,
            max_tool_calls=max_tool_calls,
            max_seconds=max_seconds,
            raw=data,
        )

    # -- tool-level checks -------------------------------------------------

    def check_tool_allowed(self, tool_name: str) -> Decision:
        if tool_name not in self.allowed_tools:
            return Decision(False, f"tool '{tool_name}' is not in policy.tools.allowed")
        if tool_name in self.require_approval:
            return Decision(True, "tool requires human approval", needs_approval=True)
        return Decision(True, "tool is allowed by policy")

    def check_shell_command(self, command: str) -> Decision:
        """Check a shell command string against the command allowlist.

        The command is what will be handed to `sh -c`, so a single call can
        contain several commands chained with ; && || | &, or hide one inside
        $(...) / backticks / process substitution. We split on the former and
        flatly refuse the latter, since we cannot safely enumerate what they
        would run without actually being a shell parser.
        """
        if self.allowed_commands is None:
            # No allowlist configured: policy explicitly allows any command.
            return Decision(True, "no shell.allowed_commands configured; all commands allowed")

        for bad in _DANGEROUS_SUBSTRINGS:
            if bad in command:
                return Decision(
                    False,
                    f"command contains '{bad}', which can hide another command "
                    "from the allowlist check and is always blocked",
                )

        try:
            tokens = shlex.split(_space_out_metacharacters(command), comments=False)
        except ValueError as e:
            return Decision(False, f"could not parse shell command: {e}")

        if not tokens:
            return Decision(False, "empty shell command")

        allowed = set(self.allowed_commands)
        commands_found = []
        expect_new_command = True
        for tok in tokens:
            if tok in _COMMAND_SEPARATORS:
                expect_new_command = True
                continue
            if expect_new_command:
                commands_found.append(tok)
                expect_new_command = False

        for cmd in commands_found:
            # Only compare the program name (strip any path component so
            # "/usr/bin/cat" and "cat" are judged the same way).
            base = cmd.rsplit("/", 1)[-1]
            if base not in allowed:
                return Decision(
                    False,
                    f"command '{base}' is not in policy.tools.shell.allowed_commands "
                    f"(full call: {command!r})",
                )
        return Decision(True, "all commands in the call are in the allowlist")

    # -- budget --------------------------------------------------------

    def tool_calls_exhausted(self, calls_made: int) -> bool:
        if self.max_tool_calls is None:
            return False
        return calls_made >= self.max_tool_calls

    def seconds_exhausted(self, elapsed: float) -> bool:
        if self.max_seconds is None:
            return False
        return elapsed >= self.max_seconds
