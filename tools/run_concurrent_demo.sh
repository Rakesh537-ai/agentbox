#!/usr/bin/env bash
# Demonstrates Part A.4: run at least 3 agents at once without interference.
# Each agent writes a file named after itself into its own workspace; we
# then check that no workspace contains any other agent's file.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$DIR"

WORK="$(mktemp -d)"
POLICY="$WORK/policy.yaml"
cat > "$POLICY" <<EOF
tools:
  allowed: [read_file, write_file, shell]
  shell:
    allowed_commands: [sleep, ls]
budget:
  max_tool_calls: 10
  max_seconds: 30
EOF

AGENTS=(alpha bravo charlie)
pids=()
for name in "${AGENTS[@]}"; do
    task="$WORK/task-$name.json"
    cat > "$task" <<EOF
{
  "task": "write my own marker file",
  "script": [
    {"tool_call": {"name": "write_file", "args": {"path": "$name.txt", "content": "I am $name"}}},
    {"tool_call": {"name": "shell", "args": {"command": "sleep 1; ls"}}},
    {"text": "done"}
  ]
}
EOF
    mkdir -p "$WORK/ws-$name"
    ./agentbox run --task "$task" --policy "$POLICY" --out "$WORK/trace-$name.json" \
        --workspace "$WORK/ws-$name" --agent-id "$name" &
    pids+=($!)
done

for p in "${pids[@]}"; do wait "$p"; done

echo "== checking isolation =="
ok=1
for name in "${AGENTS[@]}"; do
    files="$(ls "$WORK/ws-$name")"
    echo "ws-$name: $files"
    for other in "${AGENTS[@]}"; do
        if [ "$other" != "$name" ] && [ -e "$WORK/ws-$name/$other.txt" ]; then
            echo "FAIL: ws-$name contains $other.txt"
            ok=0
        fi
    done
done

if [ "$ok" = "1" ]; then
    echo "OK: each agent's workspace contains only its own file."
else
    echo "FAIL: workspaces leaked into each other."
    exit 1
fi
