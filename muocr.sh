# Body of the `muocr` wrapper; install.sh prepends the shebang, marker and REPO=<path>.
# muocr [-f] [-i] [-p PAGES] [-o OUT.md] FILE...   (see --help) PDF or image in, markdown out (MinerU standard tier, forced OCR).
# muocr status|search|read|list|merge|forget ...   query the local index that -i fills.
set -euo pipefail
export HF_HUB_DISABLE_IMPLICIT_TOKEN=1   # a stale HF token breaks the model load
# Silence third-party noise (transformers rope/use_fast notices, Python FutureWarnings, the
# torch NCCL exit warning, vLLM INFO lines). Errors still show.
unset PYTHONSAFEPATH   # it would hide muocr_cite.py, next to muocr_index.py, from the helper
export TRANSFORMERS_VERBOSITY=error PYTHONWARNINGS=ignore TORCH_CPP_LOG_LEVEL=ERROR VLLM_LOGGING_LEVEL=WARNING

help_text() {
  cat <<'EOF'
muocr: OCR a PDF or image into markdown with MinerU (standard tier, forced OCR, local GPU).

USAGE
  muocr [OPTIONS] FILE...                     OCR files; FILE.pdf writes FILE.md next to it
  muocr status FILE                           is this file already in the index?
  muocr search QUERY [-n N] [--doc ID]        search the local index
  muocr read LOCATOR [--image -o FILE]        print a page or block from the index
  muocr list                                  list indexed documents
  muocr cite ID [--doi DOI|--detect|--set K=V|--abnt|--csl|--bibtex]   citation of a document
  muocr merge KEEP_ID DROP_ID                 two indexed documents are the same file
  muocr forget ID                             remove a document from the index
  muocr completions bash|zsh|fish             print the shell completion script

OCR OPTIONS
  -f           overwrite existing outputs without asking. Without a terminal an existing
               output aborts the run unless -f is given. With -i, also re-OCR files already
               in the index.
  -o OUT.md    write to OUT.md instead of FILE.md (needs a single input file).
  -p PAGES     OCR only these pages: 1-5,8 or r3-r1 (counted from the end). PDF only.
               Not allowed with -i.
  -i           index the WHOLE file in the local search index (see below). With -i alone no
               .md is written; add -m for that. Re-running -i replaces the stored version.
               A file already in the index (same content) is skipped with no OCR; -f re-indexes it.
               If the text matches an indexed document (90%+), it prints "similar doc:ID score=...".
  -m           with -i, also write the .md (without -i the .md is always written).
  -h, --help   show this help.

  Figures stay embedded in the .md as base64, so the file can be much larger than the text.
  If one file of a batch fails the others are still written and the exit code is 1.

INDEX (filled by -i; the commands below only read it, except forget and cite --doi/--set)
  status FILE      look the file up by content (sha256), not by name. Prints one line, exit 0:
                     indexed doc:ID pages=N blocks=N images=N parsed=DATE path=PATH
                     not-indexed   (plus "stale doc:ID ..." if that path was indexed with other content)
                   Exit 2 only on error (e.g. no such file). Check this before any OCR.
  search QUERY     full-text search over blocks. Ignores case and accents; the last word
                   matches as a prefix. Prints: LOCATOR, block type, FILE (plus "(Author, year)" once the
                   document has a citation), snippet.
    -n N           number of hits (default 10)
    --doc ID       search one document only
  read LOCATOR     print a page or one block as markdown.
                   LOCATOR is doc:ID/page:N or doc:ID/page:N/block:M (block = position in the page).
    --image -o FILE  save the stored crop of a figure, table or equation block to FILE
  list             one line per document: id, pages, blocks, images, aliases, cite=, path
  cite ID          print the stored citation of a document: short form, then a reference line.
    --detect       list the DOIs printed on pages 1-2 (offline)
    --doi DOI      fetch the citation from doi.org (only the DOI is sent; set MUOCR_MAILTO for
                   the polite pool), show it, ask before saving (--yes skips the question)
    --set K=V      set a field by hand, repeatable: title, author ("Family, Given; ..." or one
                   institution name), year, issued (YYYY-MM-DD, day and month optional), accessed (YYYY-MM-DD, the day
                   you read the URL; else the day the URL was saved), type (unset: article-journal with a container-title, else report), publisher, container-title,
                   volume, issue, page, article-number, publisher-place, edition, editor (like author), genre (thesis: "Dissertação (Mestrado em X)"),
                   event-title, event-place, number (report), DOI, URL. Needed for guides with no DOI. -f lets --doi
                   replace a citation record with hand-set fields (also --doi with --set).
    --abnt         print the ABNT NBR 6023 reference (**bold** marks the title the norm highlights).
                   Set publisher-place=CITY for "Brasília: Editora, 2024"; without it a printed work gets [S. l.] and an online one leaves the place out.
    --csl|--bibtex print it as CSL-JSON (pandoc --citeproc, Zotero) or BibTeX; --all does every
                   document that has one: `muocr cite --all --csl > refs.json`
  merge KEEP DROP  the two ids are the same file (e.g. a re-saved copy): keep one, remove the other.
                   The removed file's content hash is remembered as an alias, so `status` on it
                   reports the kept document. Never automatic: check a "similar" hit first, because
                   a revised version of a document looks nearly identical but is a different one.
  forget ID        drop a document from the index, crops included (and the aliases pointing to it)

ENVIRONMENT
  MUOCR_DB         index file (default ~/.local/share/muocr/index.db)

EXAMPLES
  muocr scan.pdf                           scan.pdf -> scan.md
  muocr -f -o out/x.md scan.pdf            overwrite out/x.md
  muocr status book.pdf                    already indexed? (no GPU, instant)
  muocr -i book.pdf                        index it all (prints "indexed doc:ID ...")
  muocr -i -m book.pdf                     the same, and also write book.md
  muocr -f -p 1-10 book.pdf                book.md with pages 1-10 only (not indexed)
  muocr search "amicacina" -n 5
  muocr read doc:ab12cd3/page:4
  muocr read doc:ab12cd3/page:4/block:7 --image -o fig.jpg
  muocr completions fish > ~/.config/fish/completions/muocr.fish

NOTES
  One GPU job at a time: a second muocr (or another GPU job) at once runs out of VRAM.
  The first run loads the model, which takes minutes. Nothing leaves the machine.
EOF
}
usage() { help_text >&2; exit 2; }
case "${1:-}" in -h|--help) help_text; exit 0 ;; esac

# Shell completion scripts ship in the repo; this needs no venv. A file literally named `completions` is still a file.
if [[ "${1:-}" == completions && ! -f completions ]]; then
  case "${2:-}" in
    bash|zsh|fish) cat "$REPO/completions/muocr.$2"; exit 0 ;;
    *) echo "usage: muocr completions bash|zsh|fish" >&2; exit 2 ;;
  esac
fi

KIT="$REPO/.venv/bin/mineru-kit"
[[ -x "$KIT" ]] || { echo "error: $KIT not found; run $REPO/install.sh again" >&2; exit 1; }

DB="${MUOCR_DB:-${XDG_DATA_HOME:-$HOME/.local/share}/muocr/index.db}"
IDX=("$REPO/.venv/bin/python" -W ignore "$REPO/muocr_index.py" --db "$DB")  # not -I: it would drop PYTHONWARNINGS and the repo from sys.path
# A file literally named like a subcommand is still a file.
case "${1:-}" in search|read|list|forget|status|merge|cite) [[ -f "$1" ]] || exec "${IDX[@]}" "$@" ;; esac

force=0; out=""; index=0; md_flag=0; pages=""
while getopts ":fimo:p:h" opt; do
  case "$opt" in
    f) force=1 ;;
    i) index=1 ;;
    m) md_flag=1 ;;
    p) pages="$OPTARG" ;;
    h) help_text; exit 0 ;;
    o) out="$OPTARG" ;;
    *) usage ;;
  esac
done
shift $((OPTIND - 1))
(( $# )) || usage
[[ -z "$out" || $# -eq 1 ]] || { echo "error: -o needs a single input file" >&2; exit 2; }
[[ $index -eq 0 || -z "$pages" ]] || { echo "error: -i indexes the whole file; drop -p" >&2; exit 2; }
# The .md is always written, except with -i alone (index only): then -m asks for it.
md=1; [[ $index -eq 1 && $md_flag -eq 0 ]] && md=0
[[ $md -eq 1 || -z "$out" ]] || { echo "error: -o needs -m when -i is used" >&2; exit 2; }

# All checks and questions run before the model loads (loading takes minutes).
# With -i, a file whose content is already indexed is skipped here (-f re-indexes it); with -m it is
# still OCR'd when its .md is missing. The sha256 is taken once and reused by status and ingest.
declare -A seen=()
files=()
dests=()
stems=()
shas=()
for f in "$@"; do
  [[ -f "$f" ]] || { echo "error: $f: no such file" >&2; exit 1; }
  base="${f##*/}"; stem="${base%.*}"   # strip the extension from the name only, never from the path
  dir="."; [[ "$f" == */* ]] && dir="${f%/*}"
  d="${out:-$dir/$stem.md}"
  sha=""
  if [[ $index -eq 1 ]]; then
    sha="$(sha256sum -- "$f")"; sha="${sha%% *}"
    if [[ $force -eq 0 ]] && st="$("${IDX[@]}" status --sha "$sha" "$f" 2>/dev/null)" && [[ "$st" == indexed* ]] \
       && [[ $md -eq 0 || -e "$d" ]]; then
      echo "skipped $f: already ${st%%$'\n'*} (use -f to re-index)" >&2; continue
    fi
  fi
  # mineru-kit names its output after the input stem, so equal stems would clash in the temp dir
  # (this also catches two inputs that would write the same default .md).
  [[ -z "${seen[$stem]:-}" ]] || { echo "error: $f and ${seen[$stem]} share the name $stem" >&2; exit 1; }
  seen[$stem]="$f"
  files+=("$f"); dests+=("$d"); stems+=("$stem"); shas+=("$sha")
  [[ $md -eq 1 ]] || continue   # index only: no .md will be written, so nothing to overwrite
  [[ "$d" -ef "$f" ]] && { echo "error: $f would overwrite itself" >&2; exit 1; }
  [[ -d "$d" ]] && { echo "error: $d is a directory" >&2; exit 1; }
  if [[ -e "$d" && $force -eq 0 ]]; then
    [[ -t 0 ]] || { echo "error: $d exists (use -f to overwrite)" >&2; exit 1; }
    read -r -p "$d exists. Overwrite? [y/N] " ans
    [[ "$ans" == [yY]* ]] || { echo "aborted" >&2; exit 1; }
  fi
done
(( ${#files[@]} )) || { echo "Nothing to OCR: everything is already indexed." >&2; exit 0; }

# Check the index now: a bad or read-only MUOCR_DB must fail before the OCR runs, not after it.
if [[ $index -eq 1 ]]; then "${IDX[@]}" check || exit 1; fi

# With a .md the temp dir sits next to the first output: /tmp is often a small tmpfs and the
# markdown carries base64 figures. Index only produces small JSON, so the default temp dir does.
if [[ $md -eq 1 ]]; then
  mkdir -p "$(dirname "${dests[0]}")"
  tmp="$(mktemp -d -p "$(dirname "${dests[0]}")" .muocr.XXXXXX)"
else
  tmp="$(mktemp -d)"
fi
trap 'rm -rf "$tmp"' EXIT

# A failing file must not cost the others: keep going, copy what exists, report the rest.
# With -i the parse yields middle_json once; the helper fills the index and, with -m, renders the .md
# (same bytes as mineru-kit's markdown), so the model still runs once.
rc=0
fmt=markdown; [[ $index -eq 1 ]] && fmt=middle_json
extra=(); [[ -n "$pages" ]] && extra=(--pages "$pages")
"$KIT" parse --tier standard --ocr-mode ocr --format "$fmt" "${extra[@]}" -o "$tmp" -- "${files[@]}" >&2 || rc=$?

i=0
for f in "${files[@]}"; do
  stem="${stems[$i]}"
  if [[ $index -eq 1 ]]; then
    md_args=(); [[ $md -eq 1 ]] && md_args=(--md-out "$tmp/$stem.md")
    if [[ ! -f "$tmp/$stem.json" ]] || ! "${IDX[@]}" ingest --src "$f" --sha "${shas[$i]}" --json "$tmp/$stem.json" "${md_args[@]}" >&2; then
      echo "error: no index for $f" >&2; rc=1; i=$((i + 1)); continue
    fi
  fi
  if [[ $md -eq 0 ]]; then
    :   # index only: ingest printed "indexed doc:ID ..."
  elif [[ -f "$tmp/$stem.md" ]]; then
    mkdir -p "$(dirname "${dests[$i]}")"
    mv "$tmp/$stem.md" "${dests[$i]}"
    echo "wrote ${dests[$i]}"
  else
    echo "error: no output for $f" >&2; rc=1
  fi
  i=$((i + 1))
done
exit "$rc"
