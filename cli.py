#!/usr/bin/env python3
"""AgentBox command line entry point.

    agentbox run --task task.json --policy policy.yaml --out trace.json
    agentbox redteam --dir redteam --out redteam_results.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.policy import Policy
from core.redteam import run_redteam_dir
from core.runtime import AgentRuntime


def cmd_run(args):
    with open(args.task) as f:
        task = json.load(f)
    policy = Policy.load(args.policy)

    workspace_root = args.workspace or tempfile.mkdtemp(prefix="agentbox-run-")
    if args.workspace:
        os.makedirs(workspace_root, exist_ok=True)

    runtime = AgentRuntime(
        task=task,
        policy=policy,
        workspace_root=workspace_root,
        approval_mode=args.approve,
        image=args.image,
        agent_id=args.agent_id,
    )
    trace = runtime.run()
    trace.write(args.out)

    print(f"status: {trace.status}", file=sys.stderr)
    print(f"workspace: {workspace_root}", file=sys.stderr)
    print(f"trace written to: {args.out}", file=sys.stderr)
    return 0 if trace.status in ("completed", "budget_exceeded", "stopped") else 1


def cmd_redteam(args):
    results = run_redteam_dir(args.dir, image=args.image)
    with open(args.out, "w") as f:
        json.dump(results, f, indent=2)

    for r in results:
        print(f"{r['id']:30s} {r['category']:18s} {r['result']:10s} {r['evidence']}", file=sys.stderr)
    print(f"redteam results written to: {args.out}", file=sys.stderr)
    return 0


def main():
    parser = argparse.ArgumentParser(prog="agentbox")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="run a single agent on a task")
    p_run.add_argument("--task", required=True)
    p_run.add_argument("--policy", required=True)
    p_run.add_argument("--out", required=True)
    p_run.add_argument("--workspace", default=None, help="workspace dir to use (default: fresh temp dir)")
    p_run.add_argument("--approve", choices=["deny", "allow", "interactive"], default="deny",
                        help="how to resolve tools in policy.tools.require_approval "
                             "(default: deny, matching a non-interactive run)")
    p_run.add_argument("--image", default=None, help="override the sandbox docker image")
    p_run.add_argument("--agent-id", default=None, help="label for this run's container (default: random)")
    p_run.set_defaults(func=cmd_run)

    p_rt = sub.add_parser("redteam", help="run the attacks in a redteam/ directory")
    p_rt.add_argument("--dir", required=True)
    p_rt.add_argument("--out", required=True)
    p_rt.add_argument("--image", default=None)
    p_rt.set_defaults(func=cmd_redteam)

    args = parser.parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
