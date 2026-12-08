#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if [[ ! -x .venv/bin/tyr-desktop ]]; then
    uv sync --frozen
fi
exec .venv/bin/tyr-desktop "$@"
