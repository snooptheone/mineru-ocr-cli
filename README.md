# mineru-ocr-cli

Installer for `muocr`: [MinerU](https://github.com/opendatalab/MinerU) 4.x with the `standard` tier and forced OCR, as one command. PDF or image in, markdown out.

```bash
./install.sh                  # syncs deps, downloads models, writes ~/.local/bin/muocr
muocr document.pdf            # writes document.md next to it
muocr -o notes/x.md document.pdf
muocr -f docs/*.pdf           # one .md per file; the model loads once per run
./uninstall.sh                # removes the wrapper (--purge also deletes .venv)
```

The wrapper runs `mineru-kit parse <files> --tier standard --ocr-mode ocr`, so the parameters are already filled in. It also sets `HF_HUB_DISABLE_IMPLICIT_TOKEN=1`: a stale Hugging Face token in the environment makes the model download and load fail with `OAuth token signature verification failed`, and the models are public.

If an output `.md` already exists, `muocr` asks before overwriting it; `-f` skips the question, and without a terminal it aborts. All checks run before the model loads. `-o` needs a single input, and two inputs with the same file name are rejected.

MinerU embeds figures as base64 in the markdown, and `muocr` leaves them there, so the `.md` can be much larger than the text. The wrapper builds the output in a hidden `.muocr.*` folder next to the first output (not in `/tmp`, which is often a small tmpfs) and removes it on exit. After a `kill -9` or a power cut it stays behind (it may hold tens of MB of base64): delete it with `rm -rf .muocr.*`.

If one file in a batch fails, the others are still written, the failure is listed, and the exit code is 1.

## Requirements

`uv`, an NVIDIA GPU with 8 GB or more of free VRAM, and about 8 GB of disk for the environment. `muocr.sh` is the wrapper body; `install.sh` prepends the repo path and installs it, so run `install.sh` from a permanent clone and re-run it if you move the repo. `./test_scripts.sh` checks the scripts against a fake `uv`.

## Notes

- Only one GPU job at a time: vLLM takes most of an 8 GB card, so two `muocr` runs (or `muocr` plus another GPU job) at once run out of memory.
- MinerU's downloader cannot pin a model revision. `install.sh` downloads the models only when `mineru-kit models verify --tier standard` fails, so re-running it never replaces models you already tested. They live in `~/.mineru/models`; `uninstall.sh` leaves them.
- `mineru parse` with the managed local server did not start on an 8 GB card (the vLLM engine restarted until it gave up), so the wrapper uses `mineru-kit parse`, which runs the model in-process.
- Loading the model takes minutes on the first run; a 4-page scan then took about 8 s of inference.
