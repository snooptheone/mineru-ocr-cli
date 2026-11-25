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

# search names the file; a citation adds its short form
assert run("search", "alfa").split("\t")[2] == "doc.pdf", run("search", "alfa")
assert "\tcite=\t" in run("list"), "no citation yet"
sid2 = run("list").split("\t")[0]
assert run("cite", sid2).startswith("no citation stored"), run("cite", sid2)

# DOIs on pages 1-2: dash fixed, trailing punctuation dropped, duplicates removed (alfa/beta blocks get a DOI each)
mj["pages"][0]["blocks"] += [text_block("doi: 10.1056/NEJMoa2034577.", 11), text_block("https://doi.org/10.1056/nejmoa2034577", 13)]
json.dump(mj, open(f"{T}/mj.json", "w"))
make_pdf(9)
run("ingest", "--src", pdf, "--json", f"{T}/mj.json")
sid3 = [l.split("\t")[0] for l in run("list").splitlines() if l.endswith(pdf)][0]
assert run("cite", sid3, "--detect").split() == ["10.1056/NEJMoa2034577"], run("cite", sid3, "--detect")

# manual entry for a document without DOI: institution author, report type
run("cite", sid3, "--set", "author=Brasil", "--set", "year=2024", "--set", "title=Guia de Vigilância em Saúde",
    "--set", "publisher=Ministério da Saúde")
out = run("cite", sid3)
assert out.startswith("Brasil, 2024\n") and "Guia de Vigilância" in out, out
assert f"\tdoc.pdf (Brasil, 2024)\t" in run("search", "alfa"), run("search", "alfa")
assert "cite=Brasil, 2024" in run("list")
assert '"literal": "Brasil"' in run("cite", sid3, "--csl") and "@techreport{brasil2024_" in run("cite", sid3, "--bibtex")

# a DOI lookup (the doi.org answer is a saved real one; no network in tests): it replaces nothing hand-entered without -f
class FakeResponse(io.BytesIO):
    __enter__ = lambda self: self
    __exit__ = lambda self, *a: None


m.urllib.request.urlopen = lambda req, timeout=None: FakeResponse(open(f"{repo}/fixtures/doi.crossref.json", "rb").read())
try:
    run("cite", sid3, "--doi", "10.1056/NEJMoa2034577", "--yes")
    raise AssertionError("manual citation was overwritten")
except SystemExit:
    pass
# the question prompt: anything but y/s/yes/sim saves nothing; a DOI pasted as a URL is accepted
real_stdin = sys.stdin
sys.stdin = type("S", (io.StringIO,), {"isatty": lambda self: True})("n\n")
try:
    run("cite", sid3, "--doi", "https://dx.doi.org/10.1056/NEJMoa2034577", "-f")
    raise AssertionError("saved after answering n")
except SystemExit:
    pass
sys.stdin = type("S", (io.StringIO,), {"isatty": lambda self: True})("s\n")
run("cite", sid3, "--doi", "https://dx.doi.org/10.1056/NEJMoa2034577", "-f")
sys.stdin = real_stdin
assert run("cite", sid3).startswith("Polack & Thomas, 2020"), run("cite", sid3)
stored = m.connect(db).execute("SELECT bib FROM docs WHERE short_id=?", (sid3,)).fetchone()[0]
assert "affiliation" not in stored and "reference" not in stored and len(stored) < 1500, len(stored)  # only citation fields
assert '"type": "article-journal"' in stored, "Crossref's journal-article becomes CSL's article-journal"
bt = run("cite", sid3, "--bibtex")
assert bt.startswith("@article{polack2020_") and "journal = {New England Journal of Medicine}" in bt, bt
ab = run("cite", sid3, "--abnt")
assert ab.startswith("POLACK, Fernando P.; THOMAS, Stephen J. Safety and Efficacy of the BNT162b2 mRNA Covid-19 Vaccine. "
                     "**New England Journal of Medicine**, v. 383, n. 27, p. 2603-2615, 2020. DOI: 10.1056/nejmoa2034577."), ab

# ABNT for a guide without DOI: institution in capitals, missing place and URL access date; more than 3 authors collapse
g = {"type": "report", "title": "Guia de Vigilância em Saúde", "author": [{"literal": "Brasil. Ministério da Saúde"}],
     "issued": {"date-parts": [[2024]]}, "publisher": "Ministério da Saúde", "URL": "https://x.gov.br/guia",
     "accessed": {"date-parts": [[2026, 11, 25]]}}
assert m.to_abnt(g) == ("BRASIL. Ministério da Saúde. **Guia de Vigilância em Saúde**. [S. l.]: Ministério da Saúde, 2024. "
                                                "Disponível em: https://x.gov.br/guia. Acesso em: 25 nov. 2026."), m.to_abnt(g)
assert m.to_abnt({"type": "article-journal", "title": "Qual a dose?", "author": [{"family": "Silva", "given": "A"}],
                  "container-title": "Rev X", "issued": {"date-parts": [[2020]]}}) == "SILVA, A. Qual a dose? **Rev X**, 2020."
# the access date is written once, when the citation is saved, not at every export
run("cite", sid3, "--set", "URL=https://x.gov.br/guia")
assert '"accessed"' in run("cite", sid3, "--csl"), "set_bib stores the access date"
org = m.clean_csl({"type": "journal-article", "title": "T", "author": [{"name": "World Health Organization"}],
                   "issued": {"date-parts": [[2025]]}})
assert org["author"] == [{"literal": "World Health Organization"}] and m.to_abnt(org).startswith("WORLD HEALTH ORGANIZATION. T."), m.to_abnt(org)
# a new URL drops the old access date; set_bib then stamps a fresh one
old = m.csl_from_fields(["URL=https://a"], {"accessed": {"date-parts": [[2020, 1, 2]]}, "URL": "https://a"})
assert old["accessed"]["date-parts"] == [[2020, 1, 2]]
assert "accessed" not in m.csl_from_fields(["URL=https://b"], {"accessed": {"date-parts": [[2020, 1, 2]]}, "URL": "https://a"})
# an institution is cited as `Brasil` in the text; a hand-entered journal name makes it an article
assert m.short_cite(json.dumps(g)) == "Brasil, 2024" and m.cite_key(g, "x") == "brasil2024_x", m.short_cite(json.dumps(g))
assert m.csl_from_fields(["container-title=BEPA"], {"type": "report"})["type"] == "article-journal"
assert m.csl_from_fields(["container-title=BEPA", "type=report"], {"type": "report"})["type"] == "report", "explicit type wins"
try:
    run("cite", sid3, "--abnt", "--bibtex")
    raise AssertionError("two formats accepted")
except SystemExit:
    pass
# Crossref sometimes has no year, or a DataCite record in CSL shape already
assert "issued" not in m.clean_csl({"title": "T", "issued": {"date-parts": [[None]]}})
assert "issued" not in m.clean_csl({"title": "T", "issued": {"date-parts": [[]]}})
dc = m.clean_csl({"type": "dataset", "title": "D", "publisher": "Zenodo", "author": [{"literal": "Lab X"}],
                  "issued": {"date-parts": [[2023, 5]]}, "DOI": "10.5281/zenodo.1", "id": "x", "abstract": "long"})
assert dc["type"] == "dataset" and "abstract" not in dc and m.to_abnt(dc).startswith("LAB X. **D**. [S. l.]: Zenodo, 2023."), m.to_abnt(dc)
many = {"type": "book", "title": "T", "author": [{"family": f"F{i}", "given": "G"} for i in range(4)]}
assert m.to_abnt(many).startswith("F0, G et al. **T**. [S. l.]: [s. n.], [s. d.]."), m.to_abnt(many)
assert "100\\% \\& co" in m.to_bibtex({"type": "report", "title": "100% & co"}, "k"), "TeX specials are escaped"
assert r"a\textbackslash{}b" in m.to_bibtex({"type": "report", "title": "a\\b"}, "k"), "backslash is escaped"

# merge: the survivor inherits the citation it lacks
pdf4 = f"{T}/doc4.pdf"
Image.effect_noise((1240, 1754), 90).convert("RGB").save(pdf4, resolution=150)
run("ingest", "--src", pdf4, "--json", f"{T}/mj.json")
sid4 = [l.split("\t")[0] for l in run("list").splitlines() if l.endswith(pdf4)][0]
run("merge", sid4, sid3)
assert run("cite", sid4).startswith("Polack & Thomas, 2020"), "citation lost in merge"
sid3 = sid4
pdf = pdf4

# a redo of the same file keeps its citation; --all exports it
run("ingest", "--src", pdf, "--json", f"{T}/mj.json")
assert "Polack & Thomas, 2020" in run("cite", sid3), "citation lost on redo"
assert run("cite", "--all", "--abnt").startswith("POLACK, Fernando P.")
assert '"DOI": "10.1056/nejmoa2034577"' in run("cite", "--all", "--csl")

# an accented initial sorts with its plain letter in the alphabetical ABNT list
for who, sha in (("Zanetti", "z" * 64), ("Ângelo", "a" * 64)):
    con = m.connect(db)
    con.execute("INSERT INTO docs(sha256, short_id, path, bib, bib_src) VALUES(?,?,?,?,?)",
                (sha, sha[:7], f"/x/{who}.pdf", json.dumps({"type": "book", "title": "T", "author": [{"family": who, "given": "A"}]}), "manual"))
    con.commit()
lst = run("cite", "--all", "--abnt")
assert lst.index("ÂNGELO") < lst.index("ZANETTI"), lst
anon = m.connect(db)
anon.execute("INSERT INTO docs(sha256, short_id, path, bib, bib_src) VALUES(?,?,?,?,?)",
             ("m" * 64, "mmmmmmm", "/x/m.pdf", json.dumps({"type": "book", "title": "Manual"}), "manual"))
anon.commit()
lst = run("cite", "--all", "--abnt")
assert lst.index("ÂNGELO") < lst.index("**Manual**") < lst.index("ZANETTI"), lst  # no author: sorted by the title's letter
print("ok")
