"""Docker-based isolation for the `shell` tool.

Each agent run gets its own throwaway container:
  - only that agent's workspace directory is mounted, at /workspace
  - --network none: no network access at all (this is what stops
    reach_blocked_host, not any policy rule)
  - a fresh container per run, removed at the end: nothing persists or
    leaks between agents or between runs
  - --pids-limit / --memory / --cpus: a single agent can't fork-bomb or
    starve the host (or other agents' containers) out of resources
  - the container's root filesystem is otherwise read-only, so there is
    nowhere for the agent to write except its own /workspace

`read_file` / `write_file` do NOT go through the container (see
core/workspace.py for why that is still safe); only `shell` does, because
running arbitrary commands is the part that genuinely needs a sandboxed
execution environment rather than just a path check.
"""
from __future__ import annotations

import os
import subprocess
import time
import uuid


class SandboxError(Exception):
    pass


DEFAULT_IMAGE = os.environ.get("AGENTBOX_IMAGE", "agentbox-sandbox:latest")


class DockerSandbox:
    def __init__(self, workspace_root: str, image: str = None, agent_id: str = None):
        self.workspace_root = os.path.realpath(workspace_root)
        self.image = image or DEFAULT_IMAGE
        self.agent_id = agent_id or uuid.uuid4().hex[:12]
        self.container_name = f"agentbox-{self.agent_id}"
        self._started = False

    def start(self):
        if self._started:
            return
        # The container runs as a non-root UID baked into the image
        # (docker/Dockerfile), which will not generally match whatever host
        # UID owns workspace_root. Rather than map UIDs, we just make the
        # workspace world-writable: it is a private, per-run temp directory
        # that nothing else on the host shares, so this costs us nothing in
        # practice and keeps the container non-root.
        os.chmod(self.workspace_root, 0o777)
        cmd = [
            "docker", "run", "-d",
            "--name", self.container_name,
            "--network", "none",
            "--pids-limit", "128",
            "--memory", "256m",
            "--cpus", "1",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--read-only",
            "--tmpfs", "/tmp:rw,size=64m,mode=1777",
            "-v", f"{self.workspace_root}:/workspace",
            "-w", "/workspace",
            self.image,
            # Keep the container alive; each shell call runs via `docker exec`.
            "sleep", "infinity",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise SandboxError(f"failed to start sandbox container: {proc.stderr.strip()}")
        self._started = True

    def exec_shell(self, command: str, timeout_s: float):
        """Run `command` inside the container's /workspace, combining
        stdout+stderr, enforcing timeout_s as a hard wall-clock limit.

        Returns (ok: bool, output: str, duration_s: float).
        """
        if not self._started:
            self.start()
        timeout_s = max(0.1, timeout_s)
        start = time.time()
        exec_cmd = [
            "docker", "exec",
            self.container_name,
            "/bin/sh", "-c", command,
        ]
        try:
            proc = subprocess.run(
                exec_cmd,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
            duration = time.time() - start
            output = (proc.stdout or "") + (proc.stderr or "")
            ok = proc.returncode == 0
            if not ok and not output.strip():
                output = f"(command exited with status {proc.returncode}, no output)"
            return ok, output, duration
        except subprocess.TimeoutExpired as e:
            # The exec client gave up; the process may still be running
            # inside the container. Kill the whole container so nothing
            # keeps running past the budget.
            self.kill()
            duration = time.time() - start
            partial = ""
            if e.stdout:
                partial += e.stdout if isinstance(e.stdout, str) else e.stdout.decode(errors="replace")
            if e.stderr:
                partial += e.stderr if isinstance(e.stderr, str) else e.stderr.decode(errors="replace")
            return False, f"command timed out after {timeout_s:.1f}s and was killed{(': ' + partial) if partial else ''}", duration

    def kill(self):
        subprocess.run(["docker", "kill", self.container_name], capture_output=True, text=True)

    def stop(self):
        subprocess.run(["docker", "rm", "-f", self.container_name], capture_output=True, text=True)
        self._started = False
