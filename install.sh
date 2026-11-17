#!/usr/bin/env bash
# Install the `muocr` command into ~/.local/bin: syncs MinerU, downloads the
# standard-tier models, writes a wrapper with the parameters already filled in.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$REPO/lib.sh"
BIN_DIR="${TARGET%/*}"

command -v uv >/dev/null 2>&1 || {
  echo "error: uv not found in PATH. Install it first: https://docs.astral.sh/uv/" >&2
  exit 1
}

if [[ -e "$TARGET" || -L "$TARGET" ]] && ! sed -n 2p "$TARGET" 2>/dev/null | grep -qxF "$MARKER"; then
  echo "error: $TARGET exists and was not created by this installer; not overwriting." >&2
  exit 1
fi

echo "Syncing dependencies (torch, vllm etc., ~8 GB, this can take a while)..."
uv sync --project "$REPO"

# A stale HF token in the environment makes the download fail with
# "OAuth token signature verification failed"; the models are public.
echo "Downloading MinerU standard-tier models..."
HF_HUB_DISABLE_IMPLICIT_TOKEN=1 uv run --project "$REPO" mineru-kit models download --tier standard

mkdir -p "$BIN_DIR"
rm -f "$TARGET"
REPO_Q="$(printf '%q' "$REPO")"  # survives spaces, $ and quotes in the path
{
  printf '#!/usr/bin/env bash\n%s\nREPO=%s\n' "$MARKER" "$REPO_Q"
  cat "$REPO/muocr.sh"
} > "$TARGET"
chmod +x "$TARGET"
echo "Installed $TARGET -> $REPO"

case ":${PATH}:" in
  *":${BIN_DIR}:"*) ;;
  *) echo "warning: $BIN_DIR is not in PATH. Add to your shell rc:"
     echo "  export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
esac
