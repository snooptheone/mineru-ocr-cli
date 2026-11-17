#!/usr/bin/env bash
# Self-check for install.sh / uninstall.sh / muocr.sh: fake uv and mineru-kit, temp HOME,
# repo path with special chars.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT

R="$T/a\$b c"
mkdir -p "$T/bin" "$T/home" "$R" "$T/in"
cp "$SRC"/{install.sh,uninstall.sh,lib.sh,muocr.sh,muocr_index.py} "$R/"

# fake mineru-kit: logs its args; `parse` writes <stem>.md (with a base64 image) into -o dir
# for each input, except files named bad*, which make it exit 1; `models` tracks a marker file.
cat > "$T/kit" <<'EOS'
#!/bin/bash
echo "mineru-kit $*" >> "$FAKE_LOG"
case "$1 $2" in
  "models verify") [[ -f "$FAKE_MODELS" ]]; exit ;;
  "models download") touch "$FAKE_MODELS"; exit 0 ;;
esac
args=("$@"); for ((i = 0; i < ${#args[@]}; i++)); do [[ "${args[i]}" == -o ]] && out="${args[i+1]}"; done
rc=0
for a in "$@"; do
  [[ -f "$a" ]] || continue
  b="${a##*/}"; s="${b%.*}"
  if [[ "$b" == bad* ]]; then rc=1; else echo "text ![](data:image/png;base64,AAAA) end" > "$out/$s.md"; fi
done
exit "$rc"
EOS
# fake uv: `sync --project X` creates X/.venv/bin/mineru-kit and a python (the index helper needs only stdlib)
cat > "$T/bin/uv" <<'EOS'
#!/bin/bash
echo "uv $*" >> "$FAKE_LOG"
if [[ "$1" == sync ]]; then mkdir -p "$3/.venv/bin"; cp "$FAKE_KIT" "$3/.venv/bin/mineru-kit"; ln -sf "$(command -v python3)" "$3/.venv/bin/python"; fi
exit 0
EOS
chmod +x "$T/bin/uv" "$T/kit"
export HOME="$T/home" FAKE_LOG="$T/log" FAKE_KIT="$T/kit" FAKE_MODELS="$T/models" PATH="$T/bin:$PATH"
W="$HOME/.local/bin/muocr"

fail() { echo "FAIL: $*" >&2; exit 1; }

bash "$R/install.sh" >/dev/null
grep -q "mineru-kit models download --tier standard" "$FAKE_LOG" || fail "models not downloaded"
: > "$FAKE_LOG"
bash "$R/install.sh" >/dev/null || fail "install not idempotent"
grep -q "models download" "$FAKE_LOG" && fail "install re-downloaded models that were present"

# wrapper: fixed parameters, base64 kept, default output next to the input
touch "$T/in/a.pdf" "$T/in/b.png"
: > "$FAKE_LOG"
"$W" "$T/in/a.pdf" "$T/in/b.png" >/dev/null 2>&1
grep -q -- "--tier standard --ocr-mode ocr" "$FAKE_LOG" || fail "tier/ocr flags"
[[ "$(grep -c 'mineru-kit parse' "$FAKE_LOG")" == 1 ]] || fail "model must load once per run"
[[ "$(cat "$T/in/a.md")" == "text ![](data:image/png;base64,AAAA) end" && -f "$T/in/b.md" ]] || fail "outputs"
[[ -z "$(find "$T/in" -name '.muocr.*')" ]] || fail "temp dir left behind"

# existing output: aborts without a terminal, -f overwrites
"$W" "$T/in/a.pdf" >/dev/null 2>&1 && fail "overwrote without -f"
"$W" -f -o "$T/in/x.md" "$T/in/a.pdf" >/dev/null 2>&1 && [[ -f "$T/in/x.md" ]] || fail "-f/-o"
"$W" -o "$T/o.md" "$T/in/a.pdf" "$T/in/b.png" >/dev/null 2>&1 && fail "-o with two inputs"
mkdir "$T/in/sub"; touch "$T/in/sub/a.pdf"
"$W" -f "$T/in/a.pdf" "$T/in/sub/a.pdf" >/dev/null 2>&1 && fail "same-stem inputs accepted"
touch "$T/in/c.pdf" "$T/in/c.png"
"$W" -f "$T/in/c.pdf" "$T/in/c.png" >/dev/null 2>&1 && fail "inputs writing the same .md accepted"

# a file without extension in a folder with a dot keeps its folder
mkdir "$T/in/dir.v1"; touch "$T/in/dir.v1/noext"
"$W" -f "$T/in/dir.v1/noext" >/dev/null 2>&1 && [[ -f "$T/in/dir.v1/noext.md" ]] || fail "dot folder / no extension"

# an input is never overwritten by its own output
touch "$T/in/self.md"
"$W" -f "$T/in/self.md" >/dev/null 2>&1 && fail "input overwrote itself"
( cd "$T/in" && "$W" -f self.md >/dev/null 2>&1 ) && fail "relative input overwrote itself"

# a moved repo gives a clear message, not "No such file"
mv "$R/.venv" "$R/.venv.off"
msg="$("$W" -f "$T/in/a.pdf" 2>&1 || true)"
[[ "$msg" == *"install.sh again"* ]] || fail "missing venv message"
mv "$R/.venv.off" "$R/.venv"

# a file name starting with "-" is a file, not an option
touch "$T/in/-d.pdf"
( cd "$T/in" && "$W" -f -- -d.pdf >/dev/null 2>&1 ) && [[ -f "$T/in/-d.md" ]] || fail "dash file name"

# one failing file does not cost the others, but the exit code says so
touch "$T/in/bad.pdf" "$T/in/good.pdf"
"$W" -f "$T/in/bad.pdf" "$T/in/good.pdf" >/dev/null 2>&1 && fail "failure exited 0"
[[ -f "$T/in/good.md" && ! -e "$T/in/bad.md" ]] || fail "partial results"

# -o pointing at a folder is an error, not a file inside it
"$W" -f -o "$T/in/sub" "$T/in/good.pdf" >/dev/null 2>&1 && fail "-o folder accepted"

# -o creates missing folders
"$W" -f -o "$T/new/dir/g.md" "$T/in/good.pdf" >/dev/null 2>&1 && [[ -f "$T/new/dir/g.md" ]] || fail "-o in a new folder"

# help: detailed on -h/--help (exit 0, stdout), shown on a usage error (exit 2, stderr), works without a venv
[[ "$("$W" --help)" == *"-p PAGES"*"INDEX"*"MUOCR_DB"* ]] || fail "--help text"
[[ "$("$W" -h)" == "$("$W" --help)" ]] || fail "-h differs from --help"
msg="$("$W" 2>&1 >/dev/null)" && fail "no arguments exited 0"
[[ "$msg" == *"PARSE OPTIONS"* ]] || fail "usage error should print the help"
mv "$R/.venv" "$R/.venv.off"; "$W" --help >/dev/null 2>&1 || fail "--help needs the venv"; mv "$R/.venv.off" "$R/.venv"
"$W" search --help 2>&1 | grep -q "prefix" || fail "search --help"

# -p goes to mineru-kit as --pages; -i asks for middle_json, otherwise markdown
: > "$FAKE_LOG"
"$W" -f -p 2-3 "$T/in/good.pdf" >/dev/null 2>&1
grep -q -- "--format markdown --pages 2-3" "$FAKE_LOG" || fail "-p / default format"
: > "$FAKE_LOG"
"$W" -f -i "$T/in/good.pdf" >/dev/null 2>&1 || true   # no docvortex in the test venv: only the flags are checked
grep -q -- "--format middle_json" "$FAKE_LOG" || fail "-i format"
grep -q -- "--pages" "$FAKE_LOG" && fail "--pages passed without -p"

# local index: seeded through the helper, queried through the wrapper
export MUOCR_DB="$T/idx/index.db"
python3 -I - "$R" <<'EOP'
import sys; sys.path.insert(0, sys.argv[1])
import muocr_index as m, os
con = m.connect(os.environ["MUOCR_DB"])
sid = m.store(con, "ab" * 32, "/x/doc.pdf", [
  {"page": 1, "block": 1, "type": "text", "md": "Dose de amicacina: 15 mg/kg", "images": []},
  {"page": 2, "block": 5, "type": "image", "md": "![figure](page:2/block:5)\n\nFigura: curva",
   "images": [("image/png", b"\x89PNGdata")]}])
assert sid == "abababa", sid
# re-indexing page 2 when it now has no blocks must empty it, not leave the old rows
m.store(con, "ab" * 32, "/x/doc.pdf", [], pages=[2])
assert con.execute("SELECT COUNT(*) FROM blocks WHERE page=2").fetchone()[0] == 0, "stale page kept"
m.store(con, "ab" * 32, "/x/doc.pdf", [
  {"page": 2, "block": 5, "type": "image", "md": "![figure](page:2/block:5)\n\nFigura: curva",
   "images": [("image/png", b"\x89PNGdata")]}])
assert m.plain_text("PAM < 65 e FC > 100") == "PAM < 65 e FC > 100", "lone < and > are text"
assert m.plain_text("<table><tr><td>CICr &gt; 50</td><td>7,5mg</td></tr></table>") == "CICr > 50 7,5mg", "table tags go"
EOP
[[ "$("$W" search AMICACINA)" == "doc:abababa/page:1/block:1"$'\t'"text"$'\t'*"[amicacina]"* ]] || fail "search (case/accent-insensitive)"
[[ -z "$("$W" search inexistente)" ]] || fail "search should be empty"
[[ "$("$W" search 'amicacina" NEAR(' 2>&1)" != *rror* ]] || fail "search must not break on FTS syntax"
[[ "$("$W" search 'amicacina"' 2>&1)" == *amicacina* ]] || fail "search with a stray quote"
[[ "$("$W" read doc:abababa/page:2)" == *"](doc:abababa/page:2/block:5)"* ]] || fail "read page"
[[ "$("$W" read doc:abababa/page:1/block:1)" == "Dose de amicacina: 15 mg/kg" ]] || fail "read block"
"$W" read doc:abababa/page:2/block:5 --image -o "$T/fig.png" >/dev/null && [[ "$(cat "$T/fig.png")" == $'\x89PNGdata' ]] || fail "read --image"
"$W" read doc:abababa/page:1/block:1 --image -o "$T/no.png" >/dev/null 2>&1 && fail "image from a block without one"
"$W" read doc:ffff/page:1 >/dev/null 2>&1 && fail "unknown doc read"
[[ "$("$W" list)" == "abababa"*"pages=2"*"blocks=2"*"images=1"* ]] || fail "list"
touch "$T/in/search"; ( cd "$T/in" && "$W" -f search >/dev/null 2>&1 ) && [[ -f "$T/in/search.md" ]] || fail "file named like a subcommand"
mkdir -p "$T/in/list"; ( cd "$T/in" && "$W" list >/dev/null ) || fail "folder named list hijacked the subcommand"
"$W" forget abababa && [[ -z "$("$W" list)" && -z "$("$W" search amicacina)" ]] || fail "forget"
unset MUOCR_DB

# a foreign muocr is neither overwritten nor removed
rm "$W"; printf 'x\ny\n' > "$W"
bash "$R/install.sh" >/dev/null 2>&1 && fail "install overwrote foreign file"
bash "$R/uninstall.sh" >/dev/null 2>&1
[[ "$(cat "$W")" == $'x\ny' ]] || fail "uninstall touched foreign file"

# uninstall removes ours, twice is fine, --purge drops .venv
rm "$W"; bash "$R/install.sh" >/dev/null
bash "$R/uninstall.sh" >/dev/null
[[ ! -e "$W" && -d "$R/.venv" ]] || fail "plain uninstall"
bash "$R/uninstall.sh" >/dev/null || fail "uninstall not idempotent"
bash "$R/uninstall.sh" --purge >/dev/null
[[ ! -e "$R/.venv" ]] || fail "--purge kept .venv"

# ingest (render, figure crop, block numbers) needs the real MinerU venv: skipped without it
PYT="${MUOCR_TEST_PY:-$SRC/.venv/bin/python}"
if [[ -x "$PYT" ]]; then
  PYTHONWARNINGS=ignore "$PYT" -I "$SRC/test_index.py" "$SRC" >/dev/null || fail "test_index.py"
else
  echo "skipped test_index.py: no $PYT (set MUOCR_TEST_PY)"
fi

echo "ok"
