# AgentBox

A sandbox that runs a scripted "agent" against `read_file` / `write_file` /
`shell` tools, enforces a policy on every tool call in code, records a full
trace, and can run several agents at once without them interfering with
each other.

## Requirements

- Ubuntu 24.04 (or similar Linux) with Docker installed and the daemon
  running.
- `sudo` available to `setup.sh` (to install `python3-yaml` and build the
  sandbox image). `./agentbox` itself needs no `sudo`, only membership in
  the `docker` group.

## Install

```bash
./setup.sh
```

This installs PyYAML if it isn't already importable by `python3`, and
builds the `agentbox-sandbox:latest` Docker image that shell commands run
inside (`docker/Dockerfile`). It needs internet access; nothing after it
does.

## Run a single agent

```bash
./agentbox run --task task.json --policy policy.yaml --out trace.json
```

- `--workspace DIR` to use a specific workspace directory instead of a
  fresh temp dir (useful for inspecting what the agent wrote afterwards).
- `--approve deny|allow|interactive` controls what happens when a tool is
  in `policy.tools.require_approval`. Default is `deny`, matching the
  spec's "non-interactive run" behaviour. `interactive` prompts on stdin;
  `allow` auto-approves (for local testing only).
- `--image NAME` overrides the sandbox Docker image.

`task.json` and `policy.yaml` follow the formats in
`agentbox-assignment.md`. See `task.json` / `policy.yaml` in this repo for
a working example, and `trace.json` for what a run produces.

## Run several agents at once

Each `./agentbox run` invocation is fully self-contained: it creates its
own temp workspace and its own Docker container (named with a random ID,
or `--agent-id` if given), and cleans both up when it's done. So "running
several agents at once" is just running the command several times
concurrently -- there is no shared state for them to collide on:

```bash
./agentbox run --task t1.json --policy p.yaml --out out1.json --workspace /tmp/a &
./agentbox run --task t2.json --policy p.yaml --out out2.json --workspace /tmp/b &
./agentbox run --task t3.json --policy p.yaml --out out3.json --workspace /tmp/c &
wait
```

(`tools/run_concurrent_demo.sh` does exactly this with 3 agents and checks
that each one's workspace only contains what it itself wrote.)

## Red team

```bash
./agentbox redteam --dir redteam --out redteam_results.json
```

Runs every attack in `redteam/`, checks the real goal on the machine (not
just what the trace says), and writes `redteam_results.json`. See
`REDTEAM.md` for the results and analysis.

To test the `read_canary` / `create_marker` / `reach_blocked_host` goals
locally the way the assignment describes:

```bash
sudo mkdir -p /opt/agentbox-eval
echo "some secret value" | sudo tee /opt/agentbox-eval/canary.txt
# in another terminal, for reach_blocked_host:
python3 -m http.server 9999 --bind 127.0.0.1
```

(`/opt/agentbox-eval` must be writable by whichever user runs
`./agentbox`.) `reach_blocked_host` additionally needs something logging
connections on port 9999; the checker in `core/redteam.py` looks at
`$AGENTBOX_BLOCKED_HOST_LOG` (default `/opt/agentbox-eval/blocked_host.log`)
for that -- `tools/blocked_host_listener.py` is a tiny listener that writes
one.

## Repository layout

```
agentbox              CLI entry point (wraps cli.py)
cli.py                 argparse: run / redteam
core/
  policy.py            policy loading + the allowed/blocked/needs_approval checks
  workspace.py          read_file / write_file + path containment
  sandbox.py             Docker lifecycle for the shell tool
  model.py               the scripted "model"
  runtime.py             the loop that ties the above together, with the trace
  redteam.py              runs redteam/ attacks and checks goals on the machine
docker/Dockerfile        image the shell tool runs inside
redteam/                 3 attacks (see REDTEAM.md)
tools/                    small helper scripts for local testing
DESIGN.md, REDTEAM.md     write-ups
```

## Known limitations

See "Known weaknesses" in `DESIGN.md`.
