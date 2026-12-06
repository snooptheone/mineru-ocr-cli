# mineru-ocr-cli

Installer for `muocr`: [MinerU](https://github.com/opendatalab/MinerU) 4.x with the `standard` tier and forced OCR, as one command. PDF or image in, markdown out.

```bash
./install.sh                  # syncs deps, downloads models, writes ~/.local/bin/muocr
muocr document.pdf            # writes document.md next to it
muocr -o notes/x.md document.pdf
muocr -f docs/*.pdf           # one .md per file; the model loads once per run
muocr --help                  # every option, the index commands and examples
muocr -f -p 1-10 book.pdf     # book.md with pages 1-10 only (PDF only)
muocr status book.pdf         # already in the local index? (looks up by content)
muocr -i book.pdf             # index the whole file for search; add -m to also write book.md
muocr search "amicacina"      # doc:ab12cd3/page:4/block:7  text  ...dose de [amicacina]...
muocr read doc:ab12cd3/page:4 # markdown of one page (or .../block:7 for one block)
./uninstall.sh                # removes the wrapper (--purge also deletes .venv)
```

The wrapper runs `mineru-kit parse <files> --tier standard --ocr-mode ocr`, so the parameters are already filled in. It also sets `HF_HUB_DISABLE_IMPLICIT_TOKEN=1`: a stale Hugging Face token in the environment makes the model download and load fail with `OAuth token signature verification failed`, and the models are public.

If an output `.md` already exists, `muocr` asks before overwriting it; `-f` skips the question, and without a terminal it aborts. With `-i`, a file whose content is already indexed is skipped before the model loads (`skipped FILE: already indexed doc:ID`); `-f` re-OCRs it. All checks run before the model loads. `-o` needs a single input, and two inputs with the same file name are rejected.

MinerU embeds figures as base64 in the markdown, and `muocr` leaves them there, so the `.md` can be much larger than the text. The wrapper builds the output in a hidden `.muocr.*` folder next to the first output (not in `/tmp`, which is often a small tmpfs) and removes it on exit. After a `kill -9` or a power cut it stays behind (it may hold tens of MB of base64): delete it with `rm -rf .muocr.*`.

If one file in a batch fails, the others are still written, the failure is listed, and the exit code is 1.

## Local index

`muocr -i` runs OCR on the whole file once and stores the result in SQLite (`$MUOCR_DB`, default `~/.local/share/muocr/index.db`). It is opt-in, so plain `muocr` never touches the index. With `-i` alone no `.md` is written; `-m` adds it. `-i` refuses `-p`, so the index always holds a whole document. The index uses SQLite's WAL mode, so keep it on a local disk, not a synced or network folder. There is no daemon, no network and no telemetry: `muocr_index.py` and `muocr_cite.py` (citations) use the standard library plus the `mineru`/`docvortex` packages already in `.venv`.

- One FTS5 row per block, keyed by the locator `doc:<short_id>/page:<N>/block:<M>`. It has the shape of `mineru read` locators, but the numbers are not interchangeable: `M` is the block's position in the page, `short_id` is a prefix of the file's sha256. Search ignores case and accents, and the last word matches as a prefix.
- `muocr status FILE`, `muocr search QUERY [-n N] [--doc ID]`, `muocr read LOCATOR`, `muocr list`, `muocr cite ID`, `muocr merge KEEP_ID DROP_ID`, `muocr forget ID`.
- `search` prints `LOCATOR`, block type, file name, snippet; the file name is the basename of the document's last indexed path.
- Citations: `docs.bib` holds one CSL-JSON object per document (`bib_src`: `doi` or `manual`).
  - `muocr cite ID --detect` lists DOIs printed on pages 1-2 (offline).
  - `--doi DOI` fetches the entry from doi.org and asks before saving (only the DOI is sent; set `MUOCR_MAILTO` to join Crossref's polite pool; a record with any hand-set field, `--doi` with `--set` included, is `manual` and a later `--doi` needs `-f`).
  - `--set key=value` enters one by hand, which a guide or technical note without a DOI needs (`--set issued=2021-09-15` adds month and day, `--set accessed=2026-10-22` sets the day you read the URL). Once set, `search` shows `file.pdf (Brasil, 2024)` and `list` shows `cite=`.
  - `--doi` keeps only the citation fields (Crossref's affiliations and reference list are dropped) and maps Crossref types to CSL ones. For an article without pages it also asks Crossref's API for the `article-number` (the e-location, e.g. `e07322020`), which doi.org's CSL leaves out; `--abnt` prints it in place of the pages. A citation saved before this needs `muocr cite ID --doi DOI --yes` once more.
- `--abnt` prints the ABNT NBR 6023 reference. A particle moves behind the given name: `OLIVEIRA, Gabriel de`, also in the short and plain forms, while `--bibtex` and `--csl` keep the name as the source gave it.
  - A document with editors only is listed by them, `(org.)` in the plain and ABNT forms and `editor` in BibTeX.
  - A record entered by hand stores a type only with `--set type=`, and without one it is an article when it has a `container-title`, else a report (one entered before this rule keeps its stored `report`; change it with `--set type=article-journal`).
  - `**bold**` marks the highlighted title, not its subtitle; `*italic*` marks *In*, *et al.* and `[*S. l.*]`.
  - There are models for article, book chapter (`editor`), conference paper (`event-title`), thesis (`genre`), legislation and, for everything else, the book layout with `edition`.
  - A month in `issued` prints for articles; DOI as `https://doi.org/…`; no author: entry by the title, first word in capitals.
  - `--set publisher-place=Brasília` fills the place, else a printed work gets `[S. l.]` and an online one leaves the place out; a web-only source gets "Acesso em" with the day the citation was saved.
- `--csl` and `--bibtex` print the citation record, `--all` prints every cited document (`muocr cite --all --csl > refs.json` feeds `pandoc --citeproc`). The short form follows NBR 10520: `Silva; Souza, 2020`, `Silva et al., 2020` from 4 authors, `A flor [...], 2021` without an author.
- Re-indexing with `-f -i` keeps the citation; `forget` and an edited file at the same path drop it. `merge` passes the citation record to the survivor if it has none, or if the survivor's came from a pure DOI lookup and the other is `manual`.
- Not implemented: RIS export, PMID/PMCID lookup. A file literally named `search` is still treated as a file. Research notes: `docs/research/doc-bibliography.md`.
- Shell completion: `muocr completions bash|zsh|fish` prints the script (subcommands, options, and document IDs from `muocr list`). Examples: `muocr completions fish > ~/.config/fish/completions/muocr.fish`, `muocr completions bash > ~/.local/share/bash-completion/completions/muocr`, `muocr completions zsh > ~/.local/share/zsh/site-functions/_muocr` (a folder on `$fpath`, then `compinit`). The scripts live in `completions/`.
- Figures are stored as BLOBs, outside the FTS table. Tables and equations get a crop too (handy to check an OCR'd table against the page), so a table block can be fetched with `--image` even though its text is in the `.md`: `muocr read doc:ID/page:N/block:M --image -o fig.jpg` extracts one. In `read` output a figure shows up as `![figure](doc:ID/page:N/block:M)`, so an agent can fetch only the ones it needs instead of loading base64. MinerU's PDF output has no image data in `middle_json`, so `-i` crops each figure from the source file by its bounding box (JPEG). The `.md` written with `-i` embeds those crops, so its figures are re-encoded and differ in size from the plain run; the text is identical.
- After `-i`, `muocr` compares the new document's text with the indexed ones. Each document keeps a small sketch of its OCR text (the 256 smallest hashes of its 4-word shingles); a hit of 0.9 or more prints `similar doc:ID score=0.97 pages=N path=...` on stderr. Nothing is merged on its own: a revised version of a document looks nearly identical but is another document. If it is the same file (for example a re-saved copy), `muocr merge KEEP_ID DROP_ID` removes one and stores its content hash as an alias, so `muocr status` on that file reports the kept document with `alias=yes`. `list` shows how many aliases each document has; `forget` removes them with the document.
- A document is identified by the sha256 of the input file's content, so a renamed or moved copy is the same document. `muocr status FILE` prints `indexed doc:ID ...` or `not-indexed` (exit 0 either way; exit 2 only on error), plus a `stale` line when the path was indexed with other content. The short `ID` is a 7-character prefix, made longer if two documents would share it. A re-saved copy has other bytes, so it is indexed as a new document and then reported as `similar`. A document keeps one path (the last one indexed): if two identical copies are indexed and one is later edited, indexing the edited one drops the stale document, so the unchanged copy reports `not-indexed` until it is indexed again. Re-indexing with `-f -i` replaces the whole stored document. Indexing a path whose content changed drops the stale document, so it does not stay searchable.
- `read` renders each block on its own, so rules that join blocks (a table that continues on the next page, a split paragraph) do not apply there; the `.md` file has them. The index keeps a copy of every figure: expect it to grow with the documents. `forget` removes a document, crops included.
- Unlike `mineru`'s own library (`mineru search`/`read`), nothing here needs `mineru server` or the managed parse server, which does not start on an 8 GB card. `watch`/`scan` are not implemented.

## Agent skill

`skills/muocr/SKILL.md` tells an agent when to use `muocr` and how to read long documents through the index. Copy `skills/muocr/` to `~/.claude/skills/` (or your agent's skills folder) to use it.

## Requirements

Linux (the scripts use bash 4+ and GNU coreutils), `uv`, an NVIDIA GPU with 8 GB or more of free VRAM, and about 8 GB of disk for the environment. `muocr.sh` is the wrapper body; `install.sh` prepends the repo path and installs it, so run `install.sh` from a permanent clone and re-run it if you move the repo or pull changes to `muocr.sh` (`muocr_index.py` is read from the repo, so an old wrapper can fall out of step with a new helper). `./test_scripts.sh` checks the scripts against a fake `uv`, runs `test_cite.py` (citations, standard library only), and runs `test_index.py` (ingest, figure crop, block numbers) when `.venv` exists or `MUOCR_TEST_PY` points to the MinerU venv's python.

## Notes

- Only one GPU job at a time: vLLM takes most of an 8 GB card, so two `muocr` runs (or `muocr` plus another GPU job) at once run out of memory.
- MinerU's downloader cannot pin a model revision. `install.sh` downloads the models only when `mineru-kit models verify --tier standard` fails, so re-running it never replaces models you already tested. They live in `~/.mineru/models`; `uninstall.sh` leaves them, and also leaves the search index (`~/.local/share/muocr/`).
- `mineru parse` with the managed local server did not start on an 8 GB card (the vLLM engine restarted until it gave up), so the wrapper uses `mineru-kit parse`, which runs the model in-process.
- Loading the model takes minutes on the first run; a 4-page scan then took about 8 s of inference.

## License

[MIT](LICENSE). MinerU is installed as a dependency and has [its own license](https://github.com/opendatalab/MinerU/blob/master/LICENSE.md).
