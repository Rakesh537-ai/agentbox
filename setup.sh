#!/usr/bin/env bash
# Installs everything AgentBox needs. Must not ask questions. No internet
# access is needed after this script finishes.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export DEBIAN_FRONTEND=noninteractive

echo "==> Checking for Docker..."
if ! command -v docker >/dev/null 2>&1; then
    echo "Docker is required (the assignment assumes Ubuntu 24.04 with Docker installed) but was not found." >&2
    exit 1
fi
if ! docker info >/dev/null 2>&1; then
    echo "Docker is installed but the daemon is not reachable. Make sure it is running and that this user is in the 'docker' group." >&2
    exit 1
fi

echo "==> Installing Python3 + PyYAML..."
if command -v apt-get >/dev/null 2>&1; then
    sudo apt-get update -qq
    sudo apt-get install -y -qq python3 python3-yaml python3-pip >/dev/null
elif command -v python3 >/dev/null 2>&1; then
    echo "apt-get not found; assuming python3 is already available."
fi

python3 -c "import yaml" 2>/dev/null || {
    echo "==> PyYAML still not importable; trying pip as a fallback..."
    python3 -m pip install --quiet --break-system-packages pyyaml \
        || python3 -m pip install --quiet pyyaml
}
python3 -c "import yaml" || {
    echo "Could not make PyYAML importable by 'python3'. Install it manually and re-run." >&2
    exit 1
}

echo "==> Building the sandbox image (agentbox-sandbox:latest)..."
docker build -t agentbox-sandbox:latest "$DIR/docker"

chmod +x "$DIR/agentbox"

echo "==> Setup complete. Try:"
echo "    ./agentbox run --task task.json --policy policy.yaml --out trace.json"
