---
name: muocr
description: OCR a scanned PDF or an image with the local `muocr` command into a searchable index, and search or cite pages of documents it has already read. Use when a PDF has no usable text layer, when the user gives a photo or scan, or when asked to find something in a document read before. Always check `muocr status FILE` first. Local only; one GPU job at a time.
---

# muocr

`muocr` runs MinerU (standard tier, forced OCR) on the local GPU. It stores each document in a local index (SQLite) that you query with `search` and `read`, and can also write a markdown file. Nothing leaves the machine, so it is safe for private documents.

## When to use it

- Scanned PDF, photo of a page, screenshot: use `muocr`.
- PDF with a real text layer: try `pdftotext` first. It is instant and needs no GPU.
- Word, Excel, HTML and other formats: `muocr` cannot read them. Convert first (for example `soffice --headless --convert-to pdf`), then use `pdftotext`.
- A document read before: do not run OCR again. Use the index.

## The rule: look in the index first

Before any OCR, run `muocr status FILE`. It finds the file by content (sha256), so a renamed or moved copy is still found. It prints one line and exits 0:

- `indexed doc:ID pages=N ...`: already read. Use `muocr search` and `muocr read` with that `ID`. If the user asked to OCR this file, say it is already indexed (give the date from `parsed=`) and ask if they want to re-index it. To re-index, run `muocr -f -i FILE`: plain `-i` skips a file that is already indexed. It replaces the stored document.
- `not-indexed`: index it. Before indexing, ask the user whether they also want a `.md` file. If yes, add `-m`.
- `not-indexed` followed by `stale doc:ID ...`: the file at that path changed since it was indexed. Indexing it drops the stale document; tell the user.
- `... alias=yes`: this exact file was merged into the document shown. Treat it as indexed.

After `-i`, read the stderr. A line `similar doc:ID score=0.97 ...` means another indexed document has almost the same text. Do not merge on your own: a revised version of a document looks nearly identical but is a different document. Tell the user, show the score and the `path=`, and ask if it is the same file. If yes, run `muocr merge KEEP_ID DROP_ID` (keep the newer one, the one just indexed, unless the user says otherwise). If no, leave both.

## Commands

```bash
muocr status doc.pdf           # indexed? exit 0 either way; exit 2 only on error
muocr -i doc.pdf               # index the whole file; no .md
muocr -i -m doc.pdf            # index the whole file and also write doc.md
muocr -f -i doc.pdf            # re-index a file (plain -i skips it)
muocr -f -p 1-10 doc.pdf       # only a doc.md with pages 1-10 (PDF only); not indexed
muocr search "amicacina" [-n 10] [--doc ID]
muocr read doc:ab12cd3/page:4              # one page as markdown
muocr read doc:ab12cd3/page:4/block:7      # one block
muocr read doc:ab12cd3/page:4/block:7 --image -o fig.jpg   # the figure or table crop
muocr list                     # indexed documents
muocr cite ab12cd3             # citation: "Brasil, 2024" + a reference line (search/list show it too)
muocr cite ab12cd3 --detect    # DOIs printed on pages 1-2, offline
muocr cite ab12cd3 --doi 10.x/y --yes   # fetch from doi.org (only the DOI leaves the machine)
muocr cite ab12cd3 --set author=Brasil --set year=2024 --set title="..."   # no DOI (guides, technical notes)
muocr cite ab12cd3 --abnt     # ABNT NBR 6023 reference; --all lists every cited document, alphabetical
muocr cite --all --csl > refs.json      # export for pandoc --citeproc or Zotero (--bibtex also)
muocr merge KEEP_ID DROP_ID    # same file indexed twice: keep one, remember the other's hash as an alias
muocr forget ab12cd3           # remove one from the index, crops included
muocr --help                   # every option
```

`-i` always indexes the whole file and refuses `-p`. Without a terminal an existing `.md` makes `muocr` fail unless you pass `-f`. With `-i` alone no `.md` is written, so nothing can be overwritten. `muocr -i` skips files already indexed (checked by content, no OCR, so a batch like `muocr -i dir/*.pdf` only runs OCR on the new ones); `-f` forces a re-index.

## Reading a document

1. `muocr status FILE`. If `not-indexed`, run `muocr -i FILE`. It takes a few seconds per page after the model loads (the first load takes minutes), so a long book takes a while: run it in the background when the harness allows. It prints `indexed doc:ID (N blocks, M images)` on stderr; `muocr list` shows the IDs again. Keep the `ID`: `read` needs it.
2. Look with `muocr search` or `muocr read doc:ID/page:N`. Do not open a `.md` whole: figures are embedded as base64 and can make it huge. If you must, `grep -v 'base64,'`.
3. `search` prints the file name after the block type, so you can tell which PDF a hit is from; `cite` stores and exports the bibliography entry. A guide without a DOI needs `--set` (ask the user for author, year, title; never invent them). If `cite --doi` says the citation record has hand-set fields, ask the user before adding `-f`: it replaces what they typed. Cite with the locator `doc:ID/page:N/block:M`. The block number is the block's position in the page, and `search` and `read` print the same numbers.

`read` shows a figure as `![figure](doc:ID/page:N/block:M)`. Fetch it with `--image -o FILE` and look at the file only when the text is not enough. Tables are HTML in the markdown; their crop is also stored, which helps when OCR of a table looks wrong.

## Rules

- One GPU job at a time. A second `muocr` (or another GPU job) at once runs out of VRAM. Check `nvidia-smi` or wait.
- Never switch to MinerU's remote service. `muocr` does not expose it, and private documents must stay local.
- The index is at `$MUOCR_DB` (default `~/.local/share/muocr/index.db`). Search ignores case and accents; the last word matches as a prefix.
- A killed run can leave hidden `.muocr.*` folders next to a written `.md`. Delete them from that folder only, after listing them.
- If one file of a batch fails, the others are still written and the exit code is 1.
- If `muocr` says `.venv/bin/mineru-kit not found`, the repo moved: run its `install.sh` again.
