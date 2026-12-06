## Agent skills

### Issue tracker

Issues and specs live in GitHub Issues on `snooptheone/mineru-ocr-cli`, managed with `gh`. See `docs/agents/issue-tracker.md`.

### Triage labels

Default five-role vocabulary; each label equals its role name. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.

## Installed copy

`~/.local/bin/muocr` is a copy of `muocr.sh` taken by `install.sh`. It runs the Python files straight from the main checkout. A merged change to the wrapper, skill or completions reaches this machine through `chezmoi apply`; see `run_after_muocr-install.sh` and `update_completions` in the chezmoi source.
