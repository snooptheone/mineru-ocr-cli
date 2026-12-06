#!/usr/bin/env bash
# Self-check for install.sh / uninstall.sh / muocr.sh: fake uv and mineru-kit, temp HOME,
# repo path with special chars.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT

R="$T/a\$b c"
mkdir -p "$T/bin" "$T/home" "$R" "$T/in"
cp "$SRC"/{install.sh,uninstall.sh,lib.sh,muocr.sh,muocr_index.py,muocr_cite.py} "$R/"; cp -r "$SRC/completions" "$R/"

# fake mineru-kit: logs its args; `parse` writes <stem>.md (with a base64 image), or <stem>.json with
# --format middle_json, into the -o dir for each input, except files named bad*, which make it exit 1;
# `models` tracks a marker file.
cat > "$T/kit" <<'EOS'
#!/bin/bash
echo "mineru-kit $*" >> "$FAKE_LOG"
case "$1 $2" in
  "models verify") [[ -f "$FAKE_MODELS" ]]; exit ;;
  "models download") touch "$FAKE_MODELS"; exit 0 ;;
esac
args=("$@"); ext=md
for ((i = 0; i < ${#args[@]}; i++)); do
  [[ "${args[i]}" == -o ]] && out="${args[i+1]}"
  [[ "${args[i]}" == --format && "${args[i+1]}" == middle_json ]] && ext=json
done
rc=0
for a in "$@"; do
  [[ -f "$a" ]] || continue
  b="${a##*/}"; s="${b%.*}"
  if [[ "$b" == bad* ]]; then rc=1; else echo "text ![](data:image/png;base64,AAAA) end" > "$out/$s.$ext"; fi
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

# completions: one script per shell, valid syntax; an unknown shell is a usage error
for sh in bash zsh fish; do
  "$W" completions $sh > "$T/c.$sh" || fail "completions $sh"
  [[ -s "$T/c.$sh" ]] || fail "completions $sh empty"
  command -v $sh >/dev/null || continue
  case $sh in fish) fish --no-execute "$T/c.fish" ;; *) $sh -n "$T/c.$sh" ;; esac || fail "completions $sh syntax"
done
# bash completion keeps a file name with a space as one candidate
mkdir -p "$T/sp"; touch "$T/sp/my scan.pdf"
got="$(cd "$T/sp" && source "$T/c.bash" && COMP_WORDS=(muocr -i my) COMP_CWORD=2 && _muocr && printf '%s\n' "${COMPREPLY[@]}")"
[[ "$got" == "my scan.pdf" ]] || fail "bash completion split a name with a space: $got"
# sourcing the zsh script (eval in .zshrc) must print nothing and register the completion
if command -v zsh >/dev/null; then
  zout="$(zsh -fc 'autoload -U compinit; compinit -u -d "$1/zcd"; source "$2"; print -r -- "reg=$_comps[muocr]"' _ "$T" "$T/c.zsh" 2>&1)"
  [[ "$zout" == "reg=_muocr" ]] || fail "sourcing the zsh completion: $zout"
fi
"$W" completions powershell >/dev/null 2>&1 && fail "unknown shell accepted"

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
[[ "$msg" == *"OCR OPTIONS"* ]] || fail "usage error should print the help"
mv "$R/.venv" "$R/.venv.off"; "$W" --help >/dev/null 2>&1 || fail "--help needs the venv"; mv "$R/.venv.off" "$R/.venv"
"$W" search --help 2>&1 | grep -q "prefix" || fail "search --help"

# -p goes to mineru-kit as --pages; -i parses the whole file as middle_json and refuses -p
: > "$FAKE_LOG"
"$W" -f -p 2-3 "$T/in/good.pdf" >/dev/null 2>&1
grep -q -- "--format markdown --pages 2-3" "$FAKE_LOG" || fail "-p / default format"
: > "$FAKE_LOG"
"$W" -i "$T/in/good.pdf" >/dev/null 2>&1 || true   # no docvortex in the test venv: only the flags are checked
grep -q -- "--format middle_json" "$FAKE_LOG" || fail "-i format"
grep -q -- "--pages" "$FAKE_LOG" && fail "--pages passed with -i"
"$W" -i -p 1 "$T/in/good.pdf" >/dev/null 2>&1 && fail "-i with -p accepted"

# a bad index path fails before the OCR runs (not after it), with a readable message
touch "$T/notadir"; printf junk > "$T/garbage.db"
: > "$FAKE_LOG"
msg="$(MUOCR_DB="$T/notadir/i.db" "$W" -i "$T/in/good.pdf" 2>&1)" && fail "-i with an unusable index path succeeded"
[[ "$msg" == *"cannot open the index"* ]] || fail "unreadable message for a bad index path: $msg"
grep -q "mineru-kit parse" "$FAKE_LOG" && fail "OCR ran before the index was checked"
if [[ $EUID -ne 0 ]]; then   # root ignores file modes
  MUOCR_DB="$T/ro.db" "$W" list >/dev/null; chmod 444 "$T/ro.db"; rm -f "$T"/ro.db-wal "$T"/ro.db-shm
  : > "$FAKE_LOG"
  MUOCR_DB="$T/ro.db" "$W" -i "$T/in/good.pdf" >/dev/null 2>&1 && fail "-i with a read-only index succeeded"
  grep -q "mineru-kit parse" "$FAKE_LOG" && fail "OCR ran with a read-only index"
fi
msg="$(MUOCR_DB="$T/garbage.db" "$W" list 2>&1)" && fail "a file that is not a database was accepted"
[[ "$msg" == *"cannot open the index"* ]] || fail "message for a corrupt index: $msg"

# -i alone writes no .md; -m adds it; the overwrite check applies only when a .md is written.
# A stub helper stands in for muocr_index.py (the real one needs the MinerU venv).
mv "$R/muocr_index.py" "$R/muocr_index.py.real"
cat > "$R/muocr_index.py" <<'EOS'
import sys
a = sys.argv
if "--md-out" in a:
    open(a[a.index("--md-out") + 1], "w").write("stub md")
if "status" in a:
    print("indexed doc:stub pages=1 blocks=0 images=0 parsed=x path=y" if __import__("os").path.exists(a[-1] + ".done") else "not-indexed")
    sys.exit(0)
print("indexed doc:stub (0 blocks, 0 images)", file=sys.stderr)
EOS
rm -f "$T/in/good.md"
"$W" -i "$T/in/good.pdf" >/dev/null 2>&1 || fail "-i alone failed"
[[ ! -e "$T/in/good.md" ]] || fail "-i alone wrote a .md"
[[ -z "$(find "$T/in" -name '.muocr.*')" ]] || fail "-i left a temp dir next to the input"
"$W" -i -m "$T/in/good.pdf" >/dev/null 2>&1 && [[ "$(cat "$T/in/good.md")" == "stub md" ]] || fail "-i -m"
"$W" -i "$T/in/good.pdf" >/dev/null 2>&1 || fail "-i must not ask to overwrite a .md it does not write"
"$W" -i -o "$T/o.md" "$T/in/good.pdf" >/dev/null 2>&1 && fail "-i -o without -m accepted"
# already indexed: skipped without running mineru-kit; -f redoes it; -m still parses when the .md is missing
touch "$T/in/good.pdf.done"; rm -f "$T/in/good.md"; : > "$FAKE_LOG"
"$W" -i "$T/in/good.pdf" >/dev/null 2>&1 || fail "-i on an indexed file failed"
[[ ! -s "$FAKE_LOG" ]] || fail "-i re-ran the OCR on an indexed file"
"$W" -i -f "$T/in/good.pdf" >/dev/null 2>&1; grep -q parse "$FAKE_LOG" || fail "-i -f did not re-run the OCR"
: > "$FAKE_LOG"; "$W" -i -m "$T/in/good.pdf" >/dev/null 2>&1; grep -q parse "$FAKE_LOG" || fail "-i -m skipped a missing .md"
: > "$FAKE_LOG"; "$W" -i -m "$T/in/good.pdf" >/dev/null 2>&1; [[ ! -s "$FAKE_LOG" ]] || fail "-i -m re-ran with .md present"
rm -f "$T/in/good.pdf.done" "$T/in/good.md"
mv "$R/muocr_index.py.real" "$R/muocr_index.py"

# local index: seeded through the helper, queried through the wrapper
export MUOCR_DB="$T/idx/index.db"
printf known > "$T/in/known.pdf"; printf v2 > "$T/in/changed.pdf"; printf new > "$T/in/new.pdf"
printf copyA > "$T/in/copya.pdf"; printf copyB > "$T/in/copyb.pdf"
python3 -I - "$R" "$T/in" <<'EOP'
import sys; sys.path.insert(0, sys.argv[1])
import muocr_index as m, os
d = sys.argv[2]
con = m.connect(os.environ["MUOCR_DB"])
p1 = {"page": 1, "block": 1, "type": "text", "md": "Dose de amicacina: 15 mg/kg", "images": []}
p2 = {"page": 2, "block": 5, "type": "image", "md": "![figure](page:2/block:5)\n\nFigura: curva",
      "images": [("image/png", b"\x89PNGdata")]}
sid = m.store(con, "ab" * 32, "/x/doc.pdf", [p1, p2], 2)
assert sid == "abababa", sid
# re-indexing replaces the whole document: what is no longer there must go
m.store(con, "ab" * 32, "/x/doc.pdf", [p1], 2)
assert con.execute("SELECT COUNT(*) FROM blocks WHERE page=2").fetchone()[0] == 0, "stale page kept"
assert con.execute("SELECT COUNT(*) FROM images").fetchone()[0] == 0, "stale image kept"
m.store(con, "ab" * 32, "/x/doc.pdf", [p1, p2], 2)
# status fixtures: one file indexed, one whose path holds another version
m.store(con, m.sha256_of(f"{d}/known.pdf"), os.path.realpath(f"{d}/known.pdf"), [dict(p1, md="x")], 3)
m.store(con, "cd" * 32, os.path.realpath(f"{d}/changed.pdf"), [dict(p1, md="x")], 1)
# similarity: one changed word in 600 is a near-duplicate, unrelated text is not
words = [f"palavra{i}" for i in range(600)]
orig = dict(p1, md=" ".join(words))
near = dict(p1, md=" ".join(words[:300] + ["trocada"] + words[301:]))
m.store(con, "11" * 32, f"{d}/orig.pdf", [orig], 1)
m.store(con, "22" * 32, f"{d}/near.pdf", [near], 1)
hits = m.similar_docs(con, "22" * 32)
assert [h[1] for h in hits] == ["1111111"] and hits[0][0] >= 0.9, hits
assert m.similar_docs(con, "ab" * 32) == [], "unrelated text is not similar"
# two copies of one text, to merge from the shell
for n in "ab":
    m.store(con, m.sha256_of(f"{d}/copy{n}.pdf"), os.path.realpath(f"{d}/copy{n}.pdf"), [orig], 1)
assert m.plain_text("PAM < 65 e FC > 100") == "PAM < 65 e FC > 100", "lone < and > are text"
assert m.plain_text("<table><tr><td>CICr &gt; 50</td><td>7,5mg</td></tr></table>") == "CICr > 50 7,5mg", "table tags go"
EOP
[[ "$("$W" search AMICACINA)" == "doc:abababa/page:1/block:1"$'\t'"text"$'\t'*"[amicacina]"* ]] || fail "search (case/accent-insensitive)"
[[ -z "$("$W" search inexistente)" ]] || fail "search should be empty"
msg="$("$W" cite abababa --set year=x 2>&1)" && fail "a bad --set exited 0"
[[ "$msg" == "error: year must be a number"* ]] || fail "a citation error is not a one-line message: $msg"
[[ "$("$W" search 'amicacina" NEAR(' 2>&1)" != *rror* ]] || fail "search must not break on FTS syntax"
[[ "$("$W" search 'amicacina"' 2>&1)" == *amicacina* ]] || fail "search with a stray quote"
[[ "$("$W" read doc:abababa/page:2)" == *"](doc:abababa/page:2/block:5)"* ]] || fail "read page"
[[ "$("$W" read doc:abababa/page:1/block:1)" == "Dose de amicacina: 15 mg/kg" ]] || fail "read block"
"$W" read doc:abababa/page:2/block:5 --image -o "$T/fig.png" >/dev/null && [[ "$(cat "$T/fig.png")" == $'\x89PNGdata' ]] || fail "read --image"
"$W" read doc:abababa/page:1/block:1 --image -o "$T/no.png" >/dev/null 2>&1 && fail "image from a block without one"
"$W" read doc:ffff/page:1 >/dev/null 2>&1 && fail "unknown doc read"
"$W" list | grep -q $'^abababa\tpages=2\tblocks=2\timages=1\t' || fail "list"
PYTHONSAFEPATH=1 "$W" list >/dev/null || fail "PYTHONSAFEPATH hides muocr_cite from the helper"
[[ "$("$W" status "$T/in/known.pdf")" == "indexed doc:"*" pages=3 "* ]] || fail "status of an indexed file"
[[ "$("$W" status "$T/in/new.pdf")" == "not-indexed" ]] || fail "status of an unknown file"
[[ "$("$W" status "$T/in/changed.pdf")" == "not-indexed"$'\n'"stale doc:cdcdcdc "* ]] || fail "status of a changed file"
"$W" status "$T/in/new.pdf" >/dev/null || fail "not-indexed must exit 0"
rc=0; "$W" status "$T/in/nope.pdf" >/dev/null 2>&1 || rc=$?
[[ $rc -eq 2 ]] || fail "status of a missing file must exit 2"
touch "$T/in/search"; ( cd "$T/in" && "$W" -f search >/dev/null 2>&1 ) && [[ -f "$T/in/search.md" ]] || fail "file named like a subcommand"
mkdir -p "$T/in/list"; ( cd "$T/in" && "$W" list >/dev/null ) || fail "folder named list hijacked the subcommand"
# merge: keep A, drop B; B's content becomes an alias of A
ida="$("$W" status "$T/in/copya.pdf" | sed -E 's/^indexed doc:([0-9a-f]+) .*/\1/')"
idb="$("$W" status "$T/in/copyb.pdf" | sed -E 's/^indexed doc:([0-9a-f]+) .*/\1/')"
"$W" merge "$ida" "$ida" >/dev/null 2>&1 && fail "merge with itself"
"$W" merge "$ida" fffffff >/dev/null 2>&1 && fail "merge with an unknown id"
"$W" merge "$ida" "$idb" >/dev/null || fail "merge"
[[ "$("$W" status "$T/in/copyb.pdf")" == "indexed doc:$ida "*" alias=yes" ]] || fail "status of a merged file"
"$W" list | grep -q "^$idb" && fail "merged document still listed"
"$W" list | grep -q "^$ida.*aliases=1" || fail "alias count"
"$W" read "doc:$idb/page:1" >/dev/null 2>&1 && fail "read of a merged-away document"
# scanning the aliased file again makes it a document of its own
python3 -I - "$R" "$T/in" <<'EOP'
import sys, os; sys.path.insert(0, sys.argv[1])
import muocr_index as m
con = m.connect(os.environ["MUOCR_DB"]); f = sys.argv[2] + "/copyb.pdf"
m.store(con, m.sha256_of(f), os.path.realpath(f), [{"page": 1, "block": 1, "type": "text", "md": "novo", "images": []}], 1)
EOP
[[ "$("$W" status "$T/in/copyb.pdf")" != *"alias=yes" ]] || fail "re-scanned alias still an alias"
"$W" forget "$ida" >/dev/null; [[ "$("$W" status "$T/in/copya.pdf")" == "not-indexed" ]] || fail "forget"
"$W" forget abababa && ! "$W" list | grep -q '^abababa' && [[ -z "$("$W" search amicacina)" ]] || fail "forget"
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

# citations need only the standard library
python3 -I "$SRC/test_cite.py" "$SRC" >/dev/null || fail "test_cite.py"

# ingest (render, figure crop, block numbers) needs the real MinerU venv: skipped without it
PYT="${MUOCR_TEST_PY:-$SRC/.venv/bin/python}"
if [[ -z "${MUOCR_TEST_PY:-}" && ! -x "$PYT" ]]; then   # a linked worktree has no .venv: borrow the main checkout's
  common="$(git -C "$SRC" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" && PYT="${common%/.git}/.venv/bin/python"
fi
skipped=""
if [[ -x "$PYT" ]]; then
  PYTHONWARNINGS=ignore "$PYT" -I "$SRC/test_index.py" "$SRC" >/dev/null || fail "test_index.py"
else
  echo "skipped test_index.py: no $PYT (set MUOCR_TEST_PY)"
  skipped=" (test_index.py skipped)"
fi

echo "ok$skipped"
