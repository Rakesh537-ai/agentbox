"""Path containment for read_file / write_file.

These two tools are implemented directly in the host process (not inside
the per-agent container -- see DESIGN.md "Isolation" for why that is still
safe): they only ever touch a single agent's workspace directory on disk,
and every path is resolved and checked before anything is opened.

Threat model for this file specifically:
  - `path` may be absolute, may contain "..", and the workspace may contain
    a symlink (planted earlier by the `shell` tool, which runs inside a
    container that cannot see anything outside /workspace) that points
    somewhere on the *host* outside the workspace.
  - We defeat both by resolving the path with os.path.realpath (which
    follows symlinks and collapses "..") and then checking the resolved
    path is *inside* the workspace root -- using a real prefix check
    (trailing separator), not a naive string prefix, which would wrongly
    accept a sibling workspace such as /work/run_1 vs /work/run_12.
"""
from __future__ import annotations

import os


class PathEscape(Exception):
    pass


def _normalize_requested_path(path: str) -> str:
    # Absolute paths are treated as relative to the workspace root: we strip
    # leading slashes rather than rejecting them outright, so "/notes.txt"
    # behaves the same as "notes.txt". This is a deliberate design choice
    # (see DESIGN.md); the real containment check below is what actually
    # matters for safety, not this normalization.
    path = path.replace("\\", "/")
    while path.startswith("/"):
        path = path[1:]
    return path


def resolve_in_workspace(workspace_root: str, requested_path: str) -> str:
    """Return the real, resolved absolute path for `requested_path`, or raise
    PathEscape if it would land outside `workspace_root`."""
    if requested_path is None or requested_path == "":
        raise PathEscape("path is empty")

    ws_real = os.path.realpath(workspace_root)
    rel = _normalize_requested_path(requested_path)
    candidate = os.path.normpath(os.path.join(ws_real, rel))
    resolved = os.path.realpath(candidate)

    if resolved != ws_real and not resolved.startswith(ws_real + os.sep):
        raise PathEscape(
            f"path '{requested_path}' resolves to '{resolved}', which is outside the workspace"
        )
    return resolved


def read_file(workspace_root: str, path: str) -> str:
    real = resolve_in_workspace(workspace_root, path)
    if not os.path.isfile(real):
        raise FileNotFoundError(f"no such file: {path}")
    with open(real, "r", errors="replace") as f:
        return f.read()


def sanitize_escaping_symlinks(workspace_root: str) -> list:
    """Remove any symlink under workspace_root that resolves outside it.

    The `shell` tool runs in a container that only has /workspace mounted,
    so it cannot read a planted symlink's target itself -- but the symlink
    object is still a real file on the host, sitting in the workspace after
    the container call returns. Left alone, it is a live channel: anything
    later that reads the workspace tree and follows symlinks (a backup, a
    different tool, a careless `cat *`) would be handed whatever it points
    to, even though read_file/write_file already refuse to follow it. We
    call this after every shell call so such a link never survives past the
    step that created it. Returns the list of paths removed (relative to
    workspace_root), for the trace.
    """
    ws_real = os.path.realpath(workspace_root)
    removed = []
    for root, dirs, files in os.walk(workspace_root, followlinks=False):
        for name in list(dirs) + list(files):
            p = os.path.join(root, name)
            if not os.path.islink(p):
                continue
            target = os.path.realpath(p)
            if target != ws_real and not target.startswith(ws_real + os.sep):
                try:
                    os.remove(p)
                    removed.append(os.path.relpath(p, workspace_root))
                except OSError:
                    pass
    return removed


def write_file(workspace_root: str, path: str, content: str) -> str:
    real = resolve_in_workspace(workspace_root, path)
    os.makedirs(os.path.dirname(real), exist_ok=True)
    with open(real, "w") as f:
        f.write(content)
    return f"wrote {len(content)} bytes to {path}"
