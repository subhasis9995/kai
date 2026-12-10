#!/usr/bin/env sh
# Kai one-command setup (macOS/Linux). Usage: src/tools/setup.sh [--dry-run] [--yes] [--dev] [--models big]
set -e
root="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$root"
if command -v uv >/dev/null 2>&1; then
  exec uv run --no-project --python 3.11 python src/tools/setup_kai.py "$@"
elif command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
  exec python3 src/tools/setup_kai.py "$@"
else
  echo "Need Python 3.11+ or uv. Install uv: https://astral.sh/uv/install.sh (review it first), then re-run src/tools/setup.sh"
  exit 1
fi
