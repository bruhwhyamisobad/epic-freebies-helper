#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Build from this checkout so the container always runs the code in this repository.
docker compose up -d --build --force-recreate
docker compose logs -f
