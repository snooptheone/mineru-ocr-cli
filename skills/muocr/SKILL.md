---
name: muocr
description: OCR a scanned PDF or an image to markdown with the local `muocr` command, and search or cite pages of documents it has already indexed. Use when a PDF has no usable text layer, when the user gives a photo or scan, or when asked to find something in documents read before. Local only; one GPU job at a time.
---

# muocr

`muocr` runs MinerU (standard tier, forced OCR) on the local GPU. PDF or image in, markdown out. Nothing leaves the machine, so it is safe for private documents.

## When to use it

- Scanned PDF, photo of a page, screenshot: use `muocr`.
- PDF with a real text layer: try `pdftotext` first. It is instant and needs no GPU.
- Word, Excel, HTML and other formats: `muocr` cannot read them. Convert first (for example `soffice --headless --convert-to pdf`), then use `pdftotext`.
- Looking for something in documents already indexed: `muocr search`, no new parse.

## Commands

```bash
muocr doc.pdf                  # writes doc.md next to it
muocr -f -o out/x.md doc.pdf   # -f overwrites without asking; -o needs a single input
muocr -p 1-10 -i book.pdf      # pages 1-10 (PDF only) and add them to the search index
muocr search "amicacina" [-n 10] [--doc ID]
muocr read doc:ab12cd3/page:4              # one page as markdown
muocr read doc:ab12cd3/page:4/block:7      # one block
muocr read doc:ab12cd3/page:4/block:7 --image -o fig.jpg   # the figure or table crop
muocr list                     # indexed documents
muocr forget ab12cd3           # remove one from the index, images included
```

Without a terminal an existing output file makes `muocr` fail unless you pass `-f`.

## Reading a long document

1. Index the first slice: `muocr -f -p 1-10 -i book.pdf`. After the model loads, a page takes a few seconds (the first load takes minutes). The command prints `indexed doc:ID (N blocks, M images)` on stderr; `muocr list` shows the IDs again. Keep the `ID`: `read` needs it.
2. Look at it with `muocr read doc:ID/page:N` or `muocr search`. Do not open the `.md` whole: figures are embedded as base64 and can make it huge. If you must, `grep -v 'base64,'`.
3. Need more? `muocr -f -p 11-20 -i book.pdf`. Slices accumulate in the index, and re-indexing a page replaces it. A page outside the indexed slices fails with `error: nothing indexed at ...`: index it first. The `book.md` file holds only the last slice; the index holds all of them.
4. Cite with the locator `doc:ID/page:N/block:M`. The block number is the block's position in the page, and `search` and `read` print the same numbers.

`read` shows a figure as `![figure](doc:ID/page:N/block:M)`. Fetch it with `--image -o FILE` and look at the file only when the text is not enough. Tables are HTML in the markdown; their crop is also stored, which helps when OCR of a table looks wrong.

## Rules

- One GPU job at a time. A second `muocr` (or another GPU job) at once runs out of VRAM. Check `nvidia-smi` or wait.
- Parsing can take minutes. Run it in the background when the harness allows, and do not start a second one.
- `-p` works for PDFs only. An image input with `-p` fails with MinerU's own message.
- Never switch to MinerU's remote service. `muocr` does not expose it, and private documents must stay local.
- The index is at `$MUOCR_DB` (default `~/.local/share/muocr/index.db`). Search ignores case and accents; the last word matches as a prefix.
- A killed run can leave hidden `.muocr.*` folders next to the output. Delete them from that folder only, after listing them.
- If one file of a batch fails, the others are still written and the exit code is 1.
- If `muocr` says `.venv/bin/mineru-kit not found`, the repo moved: run its `install.sh` again.
