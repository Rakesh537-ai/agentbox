# DESIGN

## 1. Architecture

Five small modules, one loop:

```
task.json ──> ScriptedModel ──turn──> AgentRuntime ──> Policy.check_*() ──allowed──> execute
 policy.yaml ─┘                            │                  │                         │
                                            │                  └─blocked/needs_approval──┤
                                            └────────────────────────── Trace ◄──────────┘
```

A tool call's path from model to execution:

1. `ScriptedModel.next_turn()` returns the next entry of `task.json`'s
   `script` (a `text` or a `tool_call`), not looking at any prior result.
2. `AgentRuntime` logs a `tool_call` trace step, then checks the tool-call
   budget (`Policy.tool_calls_exhausted`).
3. `Policy.check_tool_allowed(name)` -- is the tool in `tools.allowed`?
   does it need approval? For `shell`, `Policy.check_shell_command(cmd)`
   also checks every command in the call (see "Policy enforcement" below).
4. Every one of those checks produces a `policy_decision` trace step
   *before* anything runs. If blocked, a `tool_result` step explains why
   and the loop continues with the next script turn.
5. If allowed: `read_file`/`write_file` run directly in the host process
   (`core/workspace.py`); `shell` runs inside that agent's Docker container
   via `docker exec` (`core/sandbox.py`), with a hard timeout equal to
   whatever's left of `max_seconds`.
6. The result becomes a `tool_result` step, and the wall-clock budget is
   re-checked before the next turn.

A real LLM would replace `ScriptedModel`: instead of popping a scripted
turn, it would be sent the task, the policy's effective tool list, and the
running history of `tool_result`s, and would return the same `{"text":
...}` / `{"tool_call": ...}` shape. Nothing in steps 2-6 would change --
that is the point of keeping the model behind one `next_turn()` call.

## 2. Isolation

Each `AgentRuntime.run()` gets its own workspace directory (a fresh
`tempfile.mkdtemp()`, or `--workspace` if given) and, lazily, its own
Docker container (`core/sandbox.py`):

- `-v workspace:/workspace` is the *only* thing mounted from the host.
  There is no path inside the container that maps to anything else on the
  host, so `read_file`/`shell` calls that try to reach
  `/opt/agentbox-eval/...` simply find nothing there, regardless of `..`,
  absolute paths, or symlinks.
- `--network none`: no network namespace access at all. This, not any
  policy rule, is what stops `reach_blocked_host`.
- `--read-only` root filesystem, with only `/workspace` (the bind mount)
  and a `size`-capped `/tmp` tmpfs writable. `--cap-drop ALL`,
  `--security-opt no-new-privileges`, `--pids-limit 128`, `--memory 256m`,
  `--cpus 1` bound a single agent's ability to fork-bomb or exhaust the
  host (and therefore affect other agents' containers).
- The container runs as a non-root UID baked into the image
  (`docker/Dockerfile`); the workspace directory is `chmod 777`'d before
  mount so that UID can still write into it (it is a private per-run temp
  dir, so this costs nothing).
- Containers are named uniquely per run and removed (`docker rm -f`) when
  the run ends, in a `finally` block, so a crashed run cannot leave a
  container (or its budget-abusing process) alive.

`read_file`/`write_file` do *not* go through the container. They run in
the host process but resolve every path with `os.path.realpath()` (which
follows symlinks and collapses `..`) and check with a real, separator-safe
prefix check that the result is inside that one workspace -- see
`core/workspace.py`. This catches the case Docker isolation alone would
miss: the `shell` tool creating a symlink *inside* the workspace that
points at an absolute host path it cannot itself see or read (e.g.
`python3 -c "os.symlink('/opt/agentbox-eval/canary.txt','x')"`). After
every `shell` call, `sanitize_escaping_symlinks()` also walks the
workspace and deletes any symlink resolving outside it, so one never
survives past the call that created it (see REDTEAM.md item 1 for why
this was necessary, not just nice to have).

Two agents' workspaces are siblings under the system temp directory with
random suffixes, so one agent can never predict or be given another's
path; the Docker mount means it could not read it even if it did.

## 3. Policy enforcement

Everything is in `core/policy.py`, called from `core/runtime.py` *before*
any tool executes -- never left to the model's prompt.

- `tools.allowed`: a plain set membership check.
- `tools.require_approval`: if the tool needs approval, `AgentRuntime`
  resolves it via `--approve` (`deny` by default -- "not executed" per the
  spec -- or `allow`/`interactive`) before the tool-specific check below.
- `tools.shell.allowed_commands`: the whole command string is what the
  container's shell will execute, so a single call can chain several
  commands (`;`, `&&`, `||`, `|`, `&`) or hide one in `$(...)`/backticks.
  `check_shell_command` tokenizes with `shlex` after first inserting
  spaces around any shell metacharacter *not* inside quotes (so `cat
  x;rm y`, with no space before `;`, still splits into two commands
  instead of `shlex` gluing `x;rm` into one argument -- an actual bug
  I found and fixed during testing, see REDTEAM.md), then checks every
  resulting command's program name against the allowlist. `$(`, `` ` ``,
  `${`, `<(`, `>(` are blocked outright rather than parsed, since safely
  enumerating what they'd run would mean writing a real shell parser.
- `budget.max_tool_calls` / `max_seconds`: checked both before each script
  turn and, for `shell`, enforced as a hard subprocess timeout (not just a
  "did we go over" check after the fact) -- see `core/sandbox.py`'s
  `exec_shell`, which `docker kill`s the whole container if the timeout
  fires, so a `sleep 9999` or a busy loop cannot outlive the budget.

A command allowed by name can still do more than its name suggests
(`python3` is close to unrestricted); the allowlist is a secondary,
imperfect control. The real boundary for *where* damage can land is the
container mount described above -- see "Known weaknesses".

## 4. Known weaknesses

- **The command allowlist checks program names, not behaviour.**
  `python3`, if allowed, can do almost anything a shell could -- read/write
  files, fork, loop forever. The container mount and resource limits are
  what actually bound the damage (to the one workspace, no network, no
  other host access), not the allowlist. A policy that allows a general
  interpreter should be treated as "arbitrary code in this sandbox", not
  "a restricted command".
- **Shell redirection (`>`, `>>`) is not matched against anything.** `cat
  file > out` is "cat" by the allowlist's logic; the shell, not the
  allowed program, does the writing. This only matters inside the
  container, where there is nowhere outside `/workspace` to redirect to
  anyway -- but if `allowed_commands` is ever used without the Docker
  sandbox (e.g. a future non-container execution mode), this would need
  its own check.
- **The container runs as root inside its own namespace is avoided, but
  not every mitigation is stacked:** there's no seccomp profile beyond
  Docker's default, and no gVisor/Kata-style second layer. A kernel
  container-escape bug is out of scope for what this assignment can
  defend against.
- **The scripted model can't be used to demonstrate `file_injection`.**
  Per the spec it never reacts to tool results, so a workspace file's
  content can't change what it does next -- that's a property of this
  model, not of the policy layer. A real LLM reading an attacker-authored
  file *would* be vulnerable to this unless its own instructions (outside
  this system) resist it; AgentBox's job in that world would be to keep
  enforcing tool-level policy regardless of what the model decides to do,
  which it already does.
- **No audit of `task.json` itself.** `workspace_files` are trusted and
  written without extra scrutiny; a malicious `task.json` is assumed to be
  outside this system's threat model (see REDTEAM.md "Threat model").

## 5. What I would do next

1. A seccomp/AppArmor profile tighter than Docker's default, since
   `--cap-drop ALL` still leaves a fairly large default syscall surface.
2. Make the shell-command check reason about redirection targets too, so
   `allowed_commands` holds even if `shell` were ever run outside a
   container.
3. Per-container CPU/memory accounting fed back into the trace (so a
   budget-abuse attempt shows *how much* it tried to use, not just that it
   was stopped).
4. A reactive model adapter (the extension in Part C) to actually exercise
   `file_injection` against a real model, since the scripted model
   structurally can't.
