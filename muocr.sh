# Body of the `muocr` wrapper; install.sh prepends the shebang, marker and REPO=<path>.
# muocr [-f] [-i] [-p PAGES] [-o OUT.md] FILE...   (see --help) PDF or image in, markdown out (MinerU standard tier, forced OCR).
# muocr search|read|list|forget ...                 query the local index that -i fills.
set -euo pipefail
export HF_HUB_DISABLE_IMPLICIT_TOKEN=1   # a stale HF token breaks the model load
# Silence third-party noise (transformers rope/use_fast notices, Python FutureWarnings, the
# torch NCCL exit warning, vLLM INFO lines). Errors still show.
export TRANSFORMERS_VERBOSITY=error PYTHONWARNINGS=ignore TORCH_CPP_LOG_LEVEL=ERROR VLLM_LOGGING_LEVEL=WARNING

help_text() {
  cat <<'EOF'
muocr: OCR a PDF or image into markdown with MinerU (standard tier, forced OCR, local GPU).

USAGE
  muocr [OPTIONS] FILE...                     parse files; FILE.pdf writes FILE.md next to it
  muocr search QUERY [-n N] [--doc ID]        search the local index
  muocr read LOCATOR [--image -o FILE]        print a page or block from the index
  muocr list                                  list indexed documents
  muocr forget ID                             remove a document from the index

PARSE OPTIONS
  -f           overwrite existing outputs without asking. Without a terminal an existing
               output aborts the run unless -f is given.
  -o OUT.md    write to OUT.md instead of FILE.md (needs a single input file).
  -p PAGES     parse only these pages: 1-5,8 or r3-r1 (counted from the end). PDF only.
  -i           also add the result to the local search index (see below).
  -h, --help   show this help.

  Figures stay embedded in the .md as base64, so the file can be much larger than the text.
  If one file of a batch fails the others are still written and the exit code is 1.

INDEX (filled by -i; the commands below only read it, except forget)
  search QUERY     full-text search over blocks. Ignores case and accents; the last word
                   matches as a prefix. Prints: LOCATOR, block type, snippet.
    -n N           number of hits (default 10)
    --doc ID       search one document only
  read LOCATOR     print a page or one block as markdown.
                   LOCATOR is doc:ID/page:N or doc:ID/page:N/block:M (block = position in the page).
    --image -o FILE  save the stored crop of a figure, table or equation block to FILE
  list             one line per document: id, pages, blocks, images, path
  forget ID        drop a document from the index, images included

ENVIRONMENT
  MUOCR_DB         index file (default ~/.local/share/muocr/index.db)

EXAMPLES
  muocr scan.pdf                           scan.pdf -> scan.md
  muocr -f -o out/x.md scan.pdf            overwrite out/x.md
  muocr -f -p 1-10 -i book.pdf             pages 1-10, also indexed (prints "indexed doc:ID ...")
  muocr search "amicacina" -n 5
  muocr read doc:ab12cd3/page:4
  muocr read doc:ab12cd3/page:4/block:7 --image -o fig.jpg

NOTES
  One GPU job at a time: a second muocr (or another GPU job) at once runs out of VRAM.
  The first run loads the model, which takes minutes. Nothing leaves the machine.
EOF
}
usage() { help_text >&2; exit 2; }
case "${1:-}" in -h|--help) help_text; exit 0 ;; esac

KIT="$REPO/.venv/bin/mineru-kit"
[[ -x "$KIT" ]] || { echo "error: $KIT not found; run $REPO/install.sh again" >&2; exit 1; }

DB="${MUOCR_DB:-${XDG_DATA_HOME:-$HOME/.local/share}/muocr/index.db}"
IDX=("$REPO/.venv/bin/python" -W ignore "$REPO/muocr_index.py" --db "$DB")  # not -I: it would drop PYTHONWARNINGS
# A file literally named like a subcommand is still a file.
case "${1:-}" in search|read|list|forget) [[ -f "$1" ]] || exec "${IDX[@]}" "$@" ;; esac

force=0; out=""; index=0; pages=""
while getopts ":fio:p:h" opt; do
  case "$opt" in
    f) force=1 ;;
    i) index=1 ;;
    p) pages="$OPTARG" ;;
    h) help_text; exit 0 ;;
    o) out="$OPTARG" ;;
    *) usage ;;
  esac
done
shift $((OPTIND - 1))
(( $# )) || usage
[[ -z "$out" || $# -eq 1 ]] || { echo "error: -o needs a single input file" >&2; exit 2; }

# All checks and questions run before the model loads (loading takes minutes).
declare -A seen=()
dests=()
stems=()
for f in "$@"; do
  [[ -f "$f" ]] || { echo "error: $f: no such file" >&2; exit 1; }
  base="${f##*/}"; stem="${base%.*}"   # strip the extension from the name only, never from the path
  dir="."; [[ "$f" == */* ]] && dir="${f%/*}"
  d="${out:-$dir/$stem.md}"
  [[ "$d" -ef "$f" ]] && { echo "error: $f would overwrite itself" >&2; exit 1; }
  [[ -d "$d" ]] && { echo "error: $d is a directory" >&2; exit 1; }
  # mineru-kit names its output after the input stem, so equal stems would clash in the temp dir
  # (this also catches two inputs that would write the same default .md).
  [[ -z "${seen[$stem]:-}" ]] || { echo "error: $f and ${seen[$stem]} share the name $stem" >&2; exit 1; }
  seen[$stem]="$f"
  dests+=("$d"); stems+=("$stem")
  if [[ -e "$d" && $force -eq 0 ]]; then
    [[ -t 0 ]] || { echo "error: $d exists (use -f to overwrite)" >&2; exit 1; }
    read -r -p "$d exists. Overwrite? [y/N] " ans
    [[ "$ans" == [yY]* ]] || { echo "aborted" >&2; exit 1; }
  fi
done

# The temp dir sits next to the first output: /tmp is often a small tmpfs and the
# markdown carries base64 figures.
mkdir -p "$(dirname "${dests[0]}")"
tmp="$(mktemp -d -p "$(dirname "${dests[0]}")" .muocr.XXXXXX)"
trap 'rm -rf "$tmp"' EXIT

# A failing file must not cost the others: keep going, copy what exists, report the rest.
# With -i the parse yields middle_json once; the helper renders the .md (same bytes as mineru-kit's
# markdown) and fills the index, so the model still runs once.
rc=0
fmt=markdown; [[ $index -eq 1 ]] && fmt=middle_json
extra=(); [[ -n "$pages" ]] && extra=(--pages "$pages")
"$KIT" parse --tier standard --ocr-mode ocr --format "$fmt" "${extra[@]}" -o "$tmp" -- "$@" >&2 || rc=$?

# mineru-kit writes <tmp>/<stem>.md; figures stay embedded as base64.
i=0
for f in "$@"; do
  if [[ $index -eq 1 && -f "$tmp/${stems[$i]}.json" ]]; then
    "${IDX[@]}" ingest --src "$f" --json "$tmp/${stems[$i]}.json" --md-out "$tmp/${stems[$i]}.md" >&2 || rc=1
  fi
  if [[ -f "$tmp/${stems[$i]}.md" ]]; then
    mkdir -p "$(dirname "${dests[$i]}")"
    mv "$tmp/${stems[$i]}.md" "${dests[$i]}"
    echo "wrote ${dests[$i]}"
  else
    echo "error: no output for $f" >&2; rc=1
  fi
  i=$((i + 1))
done
exit "$rc"
