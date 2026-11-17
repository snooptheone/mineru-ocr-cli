# Body of the `muocr` wrapper; install.sh prepends the shebang, marker and REPO=<path>.
# muocr [-f] [-o OUT.md] FILE...   PDF or image in, markdown out (MinerU standard tier, forced OCR).
set -euo pipefail
export HF_HUB_DISABLE_IMPLICIT_TOKEN=1   # a stale HF token breaks the model load

usage() { echo "usage: muocr [-f] [-o OUT.md] FILE..." >&2; exit 2; }

force=0; out=""
while getopts ":fo:" opt; do
  case "$opt" in
    f) force=1 ;;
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
for f in "$@"; do
  [[ -f "$f" ]] || { echo "error: $f: no such file" >&2; exit 1; }
  d="${out:-${f%.*}.md}"
  [[ -z "${seen[$d]:-}" ]] || { echo "error: $f and ${seen[$d]} would both write $d" >&2; exit 1; }
  seen[$d]="$f"
  # mineru-kit names its output after the input stem, so equal stems would clash in the temp dir.
  s="$(basename "${f%.*}")"
  [[ -z "${seen[stem:$s]:-}" ]] || { echo "error: $f and ${seen[stem:$s]} share the name $s" >&2; exit 1; }
  seen[stem:$s]="$f"
  dests+=("$d")
  if [[ -e "$d" && $force -eq 0 ]]; then
    [[ -t 0 ]] || { echo "error: $d exists (use -f to overwrite)" >&2; exit 1; }
    read -r -p "$d exists. Overwrite? [y/N] " ans
    [[ "$ans" == [yY]* ]] || { echo "aborted" >&2; exit 1; }
  fi
done

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
uv run --project "$REPO" mineru-kit parse "$@" --tier standard --ocr-mode ocr -o "$tmp" >&2

# mineru-kit writes <tmp>/<stem>.md; drop the base64 image payloads it embeds.
i=0
for f in "$@"; do
  stem="$(basename "${f%.*}")"
  [[ -f "$tmp/$stem.md" ]] || { echo "error: no output for $f" >&2; exit 1; }
  sed -E 's/\(data:image[^)]*\)/(image)/g' "$tmp/$stem.md" > "${dests[$i]}"
  echo "wrote ${dests[$i]}"
  i=$((i + 1))
done
