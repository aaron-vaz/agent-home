#!/usr/bin/env bash
# Runs the kb/evals suite (or a command given as arguments) in a Linux container with bubblewrap.
# usage: kb/evals/tests/linux-docker.sh [command run from the repo root as a non-root user]
# Remove the image afterwards with: docker rmi agent-evals-linux-test:local
set -euo pipefail

IMAGE=agent-evals-linux-test:local
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$here/../../.." && pwd)

if ! command -v docker >/dev/null; then
  echo "docker is required" >&2
  exit 1
fi

if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  build=$(mktemp -d)
  trap 'rm -rf "$build"' EXIT
  cat >"$build/Dockerfile" <<'EOF'
FROM debian:trixie-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends bubblewrap python3 git jq procps ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --shell /bin/bash u
USER u
WORKDIR /home/u
EOF
  docker build -t "$IMAGE" "$build"
fi

if [[ $# -gt 0 ]]; then
  command="$*"
else
  command="python3 -B -m unittest discover -s kb/evals/tests"
fi

# The three --security-opt flags are the only relaxations, and no capability is added:
# - seccomp=unconfined: docker's default profile blocks unshare of user namespaces, which bwrap needs
# - apparmor=unconfined: some hosts deny user namespaces to unprofiled programs
# - systempaths=unconfined: docker masks paths in /proc, so bwrap cannot mount a fresh /proc
# --init reaps zombies, so a killed child is not counted as alive. The repo is mounted read-only
# and copied without .git; the tests read HEAD, so the copy gets one commit.
docker run --rm --init --user u \
  --security-opt seccomp=unconfined --security-opt apparmor=unconfined --security-opt systempaths=unconfined \
  -v "$repo":/src:ro "$IMAGE" \
  bash -c 'set -euo pipefail
    mkdir -p ~/repo && cd ~/repo
    tar -C /src --exclude=.git -cf - . | tar -xf -
    git init -q
    git -c user.name=t -c user.email=t@example.invalid add -A
    git -c user.name=t -c user.email=t@example.invalid commit -qm snapshot
    '"$command"

echo "remove the image with: docker rmi $IMAGE" >&2
