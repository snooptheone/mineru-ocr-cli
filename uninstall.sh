#!/usr/bin/env bash
# Remove the `muocr` wrapper. --purge also deletes .venv.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$REPO/lib.sh"

if [[ -e "$TARGET" || -L "$TARGET" ]]; then
  if sed -n 2p "$TARGET" 2>/dev/null | grep -qxF "$MARKER"; then
    rm -f "$TARGET"
    echo "Removed $TARGET"
  else
    echo "warning: $TARGET was not created by this installer; leaving it." >&2
  fi
fi

if [[ "${1:-}" == "--purge" ]]; then
  rm -rf "$REPO/.venv"
  echo "Removed $REPO/.venv"
fi
