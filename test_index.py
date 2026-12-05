"""Ingest test for muocr_index.py. Needs the muocr venv (mineru, docvortex, Pillow); run:
    .venv/bin/python -I test_index.py <repo dir>
"""
import atexit
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile

repo = sys.argv[1]
sys.path.insert(0, repo)
import muocr_index as m  # noqa: E402
from PIL import Image  # noqa: E402

T = tempfile.mkdtemp()
atexit.register(shutil.rmtree, T, True)
pdf, db, md_out = f"{T}/doc.pdf", f"{T}/i.db", f"{T}/doc.md"


def make_pdf(seed):
    Image.effect_noise((1240, 1754), 40 + seed).convert("RGB").save(pdf, resolution=150)


def run(*argv):
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as out:
        m.main(["--db", db, *argv])
    return out.getvalue()


def run_err(*argv):
    with contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
        m.main(["--db", db, *argv])
    return err.getvalue()


def text_block(text, index):
    return {"type": "text", "index": index, "bbox": [0.1, 0.6, 0.9, 0.65],
            "content": [{"type": "text", "content": text}]}


# fixture: a real middle_json with one figure block, plus two text blocks. MinerU's indexes (5, 7, 9) do
# not start at 1 and have gaps: block numbers must follow the position in the page (1, 2, 3)
mj = json.load(open(f"{repo}/fixtures/synth.middle.json"))
fig = mj["pages"][0]["blocks"][0]
fig["index"] = 5
fig["content"][0]["index"] = 5  # the image body must carry its parent's index
fig["content"][1]["index"] = 6
mj["pages"][0]["blocks"] += [text_block("alfa", 7), text_block("beta", 9)]
json.dump(mj, open(f"{T}/mj.json", "w"))

make_pdf(0)
run("ingest", "--src", pdf, "--json", f"{T}/mj.json", "--md-out", md_out)
md = open(md_out, encoding="utf-8").read()
assert md.startswith("![](data:image/jpeg;base64,") and "alfa" in md and "beta" in md, md[:80]

lst = run("list")
assert "pages=1" in lst and "blocks=3" in lst and "images=1" in lst, lst  # three distinct blocks
sid = lst.split("\t")[0]

assert run("search", "alfa").startswith(f"doc:{sid}/page:1/block:2\t"), "alfa is the 2nd block"
assert run("search", "beta").startswith(f"doc:{sid}/page:1/block:3\t"), "beta is the 3rd block"
assert f"](doc:{sid}/page:1/block:1)" in run("read", f"doc:{sid}/page:1"), "figure placeholder"

run("read", f"doc:{sid}/page:1/block:1", "--image", "-o", f"{T}/fig.jpg")
assert open(f"{T}/fig.jpg", "rb").read(2) == b"\xff\xd8", "stored figure is a JPEG"

# the same path with new content replaces the old version instead of sitting next to it
make_pdf(5)
run("ingest", "--src", pdf, "--json", f"{T}/mj.json", "--md-out", md_out)
lst2 = run("list")
assert lst2.count("\n") == 1 and not lst2.startswith(sid), lst2  # exactly one document, the new one
assert len(run("search", "alfa").splitlines()) == 1, "stale version still searchable"

# without --md-out nothing is written but the index is filled; status finds the file by content
os.remove(md_out)
run("ingest", "--src", pdf, "--json", f"{T}/mj.json")
assert not os.path.exists(md_out) and "blocks=3" in run("list"), "index-only ingest"
assert run("status", pdf).startswith("indexed doc:"), "status of the indexed file"
make_pdf(9)
assert run("status", pdf).startswith("not-indexed\nstale doc:"), "a changed file is not-indexed + stale"

# a second file with the same text is reported as similar, but both stay until someone merges them
pdf2 = f"{T}/doc2.pdf"
Image.effect_noise((1240, 1754), 70).convert("RGB").save(pdf2, resolution=150)
err = run_err("ingest", "--src", pdf2, "--json", f"{T}/mj.json")
assert "similar doc:" in err and "score=1.00" in err, err
assert run("list").count("\n") == 2, "two documents until they are merged"

# a citation is kept with the document: search names it, and ingesting the same file again keeps it
sid2 = [l.split("\t")[0] for l in run("list").splitlines() if l.endswith(pdf2)][0]
run("cite", sid2, "--set", "author=Brasil", "--set", "year=2024", "--set", "title=Guia")
assert run("search", "alfa").count("(Brasil, 2024)") == 1, run("search", "alfa")
run("ingest", "--src", pdf2, "--json", f"{T}/mj.json")
assert run("search", "alfa").count("(Brasil, 2024)") == 1, run("search", "alfa")
print("ok")
