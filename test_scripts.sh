#!/usr/bin/env bash
# Self-check for install.sh / uninstall.sh / muocr.sh: fake uv, temp HOME, repo path with special chars.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT

R="$T/a\$b c"
mkdir -p "$T/bin" "$T/home" "$R" "$T/in"
cp "$SRC"/{install.sh,uninstall.sh,lib.sh,muocr.sh} "$R/"
# fake uv: logs its args; for `mineru-kit parse` it writes <stem>.md with a base64 image into -o dir
cat > "$T/bin/uv" <<'EOS'
#!/bin/bash
echo "uv $*" >> "$FAKE_LOG"
[[ "$*" == *"mineru-kit parse"* ]] || exit 0
args=("$@"); for ((i = 0; i < ${#args[@]}; i++)); do [[ "${args[i]}" == -o ]] && out="${args[i+1]}"; done
for a in "$@"; do [[ -f "$a" ]] && { s="$(basename "${a%.*}")"; echo "text ![](data:image/png;base64,AAAA) end" > "$out/$s.md"; }; done
exit 0
EOS
chmod +x "$T/bin/uv"
export HOME="$T/home" FAKE_LOG="$T/log" PATH="$T/bin:$PATH"
W="$HOME/.local/bin/muocr"

fail() { echo "FAIL: $*" >&2; exit 1; }

bash "$R/install.sh" >/dev/null
grep -q "mineru-kit models download --tier standard" "$FAKE_LOG" || fail "models not downloaded"
bash "$R/install.sh" >/dev/null || fail "install not idempotent"

# wrapper: fixed parameters, base64 kept, default output next to the input
touch "$T/in/a.pdf" "$T/in/b.png"
: > "$FAKE_LOG"
"$W" "$T/in/a.pdf" "$T/in/b.png" >/dev/null 2>&1
grep -q -- "--tier standard --ocr-mode ocr" "$FAKE_LOG" || fail "tier/ocr flags"
[[ "$(grep -c 'mineru-kit parse' "$FAKE_LOG")" == 1 ]] || fail "model must load once per run"
[[ "$(cat "$T/in/a.md")" == "text ![](data:image/png;base64,AAAA) end" && -f "$T/in/b.md" ]] || fail "outputs"

# existing output: aborts without a terminal, -f overwrites
"$W" "$T/in/a.pdf" >/dev/null 2>&1 && fail "overwrote without -f"
"$W" -f -o "$T/in/x.md" "$T/in/a.pdf" >/dev/null 2>&1 && [[ -f "$T/in/x.md" ]] || fail "-f/-o"
"$W" -o "$T/o.md" "$T/in/a.pdf" "$T/in/b.png" >/dev/null 2>&1 && fail "-o with two inputs"
mkdir "$T/in/sub"; touch "$T/in/sub/a.pdf"
"$W" -f "$T/in/a.pdf" "$T/in/sub/a.pdf" >/dev/null 2>&1 && fail "same-stem inputs accepted"

# a foreign muocr is neither overwritten nor removed
rm "$W"; printf 'x\ny\n' > "$W"
bash "$R/install.sh" >/dev/null 2>&1 && fail "install overwrote foreign file"
bash "$R/uninstall.sh" >/dev/null 2>&1
[[ "$(cat "$W")" == $'x\ny' ]] || fail "uninstall touched foreign file"

# uninstall removes ours, twice is fine, --purge drops .venv
rm "$W"; bash "$R/install.sh" >/dev/null
mkdir "$R/.venv"
bash "$R/uninstall.sh" >/dev/null
[[ ! -e "$W" && -d "$R/.venv" ]] || fail "plain uninstall"
bash "$R/uninstall.sh" >/dev/null || fail "uninstall not idempotent"
bash "$R/uninstall.sh" --purge >/dev/null
[[ ! -e "$R/.venv" ]] || fail "--purge kept .venv"

echo "ok"
