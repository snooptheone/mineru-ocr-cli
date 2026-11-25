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
assert run("cite", sid3).startswith("Polack; Thomas, 2020"), run("cite", sid3)
stored = m.connect(db).execute("SELECT bib FROM docs WHERE short_id=?", (sid3,)).fetchone()[0]
assert "affiliation" not in stored and "reference" not in stored and len(stored) < 1500, len(stored)  # only citation fields
assert '"type": "article-journal"' in stored, "Crossref's journal-article becomes CSL's article-journal"
bt = run("cite", sid3, "--bibtex")
assert bt.startswith("@article{polack2020_") and "journal = {New England Journal of Medicine}" in bt, bt
ab = run("cite", sid3, "--abnt")
assert ab.startswith("POLACK, Fernando P.; THOMAS, Stephen J. Safety and Efficacy of the BNT162b2 mRNA Covid-19 Vaccine. "
                     "**New England Journal of Medicine**, v. 383, n. 27, p. 2603-2615, dez. 2020. DOI: https://doi.org/10.1056/nejmoa2034577."), ab

# ABNT for a guide without DOI: institution in capitals, missing place and URL access date; more than 3 authors collapse
g = {"type": "report", "title": "Guia de Vigilância em Saúde", "author": [{"literal": "Brasil. Ministério da Saúde"}],
     "issued": {"date-parts": [[2024]]}, "publisher": "Ministério da Saúde", "URL": "https://x.gov.br/guia",
     "accessed": {"date-parts": [[2026, 11, 25]]}}
assert m.to_abnt(g) == ("BRASIL. Ministério da Saúde. **Guia de Vigilância em Saúde**. Ministério da Saúde, 2024. "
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
assert dc["type"] == "dataset" and "abstract" not in dc and m.to_abnt(dc).startswith("LAB X. **D**. Zenodo, 2023."), m.to_abnt(dc)
many = {"type": "book", "title": "T", "author": [{"family": f"F{i}", "given": "G"} for i in range(4)]}
assert m.to_abnt(many).startswith("F0, G *et al.* **T**. [*S. l.: s. n.*], [s. d.]."), m.to_abnt(many)
# the rest of NBR 6023 as the skill's references/referencias.md writes it
y = lambda n: {"date-parts": [[n]]}
person = lambda f, g: {"family": f, "given": g}
assert m.to_abnt({"type": "article-journal", "title": "T", "author": [person("Pereira", "A")], "container-title": "Rev",
                  "volume": "12", "issue": "3", "page": "112\u2013130", "issued": {"date-parts": [[2024, 9]]}, "DOI": "10.1/x"}) == \
    "PEREIRA, A. T. **Rev**, v. 12, n. 3, p. 112-130, set. 2024. DOI: https://doi.org/10.1/x.", "month and DOI as URL"
bk = {"type": "book", "title": "Comunicação pública: conceitos e práticas", "author": [person("Almeida", "R")], "edition": "2",
      "publisher": "Atlas", "publisher-place": "São Paulo", "issued": y(2021)}
assert m.to_abnt(bk) == "ALMEIDA, R. **Comunicação pública**: conceitos e práticas. 2. ed. São Paulo: Atlas, 2021.", m.to_abnt(bk)
assert m.to_abnt({**bk, "edition": "1"}).count("ed.") == 0, "a first edition is not written"
assert m.to_abnt({"type": "book", "title": "T", "issued": y(2000)}) == "T. [*S. l.: s. n.*], 2000.", "print, nothing known"
assert m.to_abnt({"type": "book", "title": "T", "publisher": "P", "issued": y(2000)}) == "T. [*S. l.*]: P, 2000."
assert m.to_abnt({"type": "webpage", "title": "Pág", "author": [{"literal": "Obs"}], "issued": y(2025), "URL": "https://u",
                  "accessed": {"date-parts": [[2026, 10, 9]]}}) == "OBS. **Pág**. 2025. Disponível em: https://u. Acesso em: 9 out. 2026.", "online: no [S. l.]"
nt = {"type": "report", "title": "A flor roxa do setor", "issued": y(1993)}
assert m.to_abnt(nt).startswith("A FLOR roxa do setor. "), "entry by title: first word in capitals, no highlight"
assert m.short_cite(json.dumps(nt)) == "A flor [...], 1993" and m.short_cite(json.dumps({"title": "Cidades", "issued": y(2020)})) == "Cidades, 2020"
assert m.short_cite(json.dumps({"title": "T", "issued": {}})) == "T, [s. d.]"
tri = {"title": "T", "issued": y(2021), "author": [person("Silva", "A"), person("Souza", "B"), person("Costa", "C")]}
assert m.short_cite(json.dumps(tri)) == "Silva; Souza; Costa, 2021"
assert m.short_cite(json.dumps({**tri, "author": tri["author"][:2]})) == "Silva; Souza, 2021"
assert m.short_cite(json.dumps({**tri, "author": tri["author"] + [person("Lima", "D")]})) == "Silva et al., 2021"
ch = {"type": "chapter", "title": "Jornalismo e verificação", "author": [person("Moura", "T")], "editor": [person("Almeida", "R.")],
      "container-title": "Comunicação pública", "publisher": "Atlas", "publisher-place": "São Paulo", "page": "45-70", "issued": y(2021)}
assert m.to_abnt(ch) == ("MOURA, T. Jornalismo e verificação. *In*: ALMEIDA, R. (org.). **Comunicação pública**. "
                         "São Paulo: Atlas, 2021. p. 45-70."), m.to_abnt(ch)
ev = {"type": "paper-conference", "title": "Ensino", "author": [person("Nunes", "P")], "event-title": "Congresso X", "event-place": "Belém",
      "publisher": "Intercom", "publisher-place": "São Paulo", "page": "1-15", "issued": y(2024)}
assert m.to_abnt(ev) == "NUNES, P. Ensino. *In*: CONGRESSO X, 2024, Belém. **Anais** [...]. São Paulo: Intercom, 2024. p. 1-15.", m.to_abnt(ev)
th = {"type": "thesis", "title": "Ética: algoritmos", "author": [person("Cardoso", "L")], "genre": "Dissertação (Mestrado em Comunicação)",
      "publisher": "PUC-Rio", "publisher-place": "Rio de Janeiro", "issued": y(2025)}
assert m.to_abnt(th) == ("CARDOSO, L. **Ética**: algoritmos. 2025. Dissertação (Mestrado em Comunicação) – PUC-Rio, Rio de Janeiro, 2025."), m.to_abnt(th)
assert m.to_abnt({"type": "book", "title": "T", "editor": [person("Silva", "J.")], "publisher": "P", "publisher-place": "L",
                  "issued": y(2000)}).startswith("SILVA, J. (org.). **T**."), "editors only: entry by them"
assert m.to_abnt({**bk, "edition": 2, "page": 7}).count("2. ed.") == 1, "edition and page may arrive as numbers"
lg = {"type": "legislation", "title": "Lei nº 13.709, de 14 de agosto de 2018. LGPD", "author": [{"literal": "Brasil"}],
      "container-title": "Diário Oficial da União", "publisher-place": "Brasília, DF", "page": "59", "issued": {"date-parts": [[2018, 8, 15]]}}
assert m.to_abnt(lg) == ("BRASIL. Lei nº 13.709, de 14 de agosto de 2018. LGPD. **Diário Oficial da União**, Brasília, DF, p. 59, 15 ago. 2018."), m.to_abnt(lg)
assert m.to_abnt({**lg, "container-title": "", "publisher": "Presidência", "publisher-place": "Brasília"}).startswith(
    "BRASIL. Lei nº 13.709, de 14 de agosto de 2018. LGPD. Brasília: Presidência, 2018."), "legislation without a journal: no highlight"
assert m.to_abnt({**ch, "container-title": ""}) == "MOURA, T. **Jornalismo e verificação**. São Paulo: Atlas, 2021.", "no book: book layout"
# an article without pages takes Crossref's article-number in their place; pages win when both exist
art = {"type": "article-journal", "title": "T", "author": [person("A", "b")], "container-title": "Rev", "volume": "54", "issued": y(2021)}
assert m.to_abnt({**art, "article-number": "e07322020"}) == "A, b. T. **Rev**, v. 54, e07322020, 2021."
assert m.to_abnt({**art, "article-number": "9", "page": "1-5"}) == "A, b. T. **Rev**, v. 54, p. 1-5, 2021."
assert "eid = {e07322020}" in m.to_bibtex({**art, "article-number": "e07322020"}, "k")
real_open = m.urllib.request.urlopen
def crossref(req, timeout=None):
    if "api.crossref.org" in req.full_url:
        return FakeResponse(b'{"message": {"article-number": "18382"}}')
    return FakeResponse(json.dumps({"type": "journal-article", "title": "T", "DOI": "10.1/x", "volume": "11",
                                    "author": [{"family": "A", "given": "b"}], "issued": y(2021)}).encode())
m.urllib.request.urlopen = crossref
assert m.fetch_csl("10.1/x")["article-number"] == "18382", "doi.org lacks it; Crossref's API has it"
asked = []
m.urllib.request.urlopen = lambda req, timeout=None: (asked.append(req.full_url), FakeResponse(json.dumps(
    {"type": "journal-article", "title": "T", "page": "1-5", "issued": y(2021)}).encode()))[1]
assert "article-number" not in m.fetch_csl("10.1/x") and len(asked) == 1, "an article with pages needs no second request"
m.urllib.request.urlopen = lambda req, timeout=None: (_ for _ in ()).throw(OSError("offline"))
_err = io.StringIO()
real_stderr, sys.stderr = sys.stderr, _err
assert m.fetch_article_number("10.1/x", "ua") == "", "no answer is not an error"
sys.stderr = real_stderr
assert "offline" in _err.getvalue(), "but the failure is said"
m.urllib.request.urlopen = real_open
# a Portuguese particle goes behind the given name, in the reference and in the call
assert m.to_abnt({"type": "book", "title": "T", "author": [person("de Oliveira", "Gabriel Nunes")], "issued": y(2026)}).startswith("OLIVEIRA, Gabriel Nunes de. ")
assert m.to_abnt({"type": "book", "title": "T", "author": [person("Dos Santos", "Luiz")], "issued": y(2026)}).startswith("SANTOS, Luiz dos. ")
assert m.to_abnt({"type": "book", "title": "T", "author": [person("De", "Ana")], "issued": y(2026)}).startswith("DE, Ana. "), "a bare `De` is the surname"
assert m.short_cite(json.dumps({"title": "T", "issued": y(2026), "author": [person("de Oliveira", "G")] * 4})) == "Oliveira et al., 2026"
assert m._abnt_author(person("de la Torre", "Maria")) == "DE LA TORRE, Maria", "Spanish `de la` is part of the surname"
# dates by hand: the access day survives its URL in any order; the month of `issued` prints for articles
acc = {"date-parts": [[2026, 10, 22]]}
assert m.csl_from_fields(["accessed=2026-10-22", "URL=https://a"])["accessed"] == acc
assert m.csl_from_fields(["URL=https://a", "accessed=2026-10-22"])["accessed"] == acc
assert m.csl_from_fields(["issued=2021-09"])["issued"] == {"date-parts": [[2021, 9]]}
assert m.to_abnt(m.csl_from_fields(["title=T", "URL=https://u", "accessed=2026-10-22", "year=2025"])).endswith("Acesso em: 22 out. 2026.")
for bad in ("accessed=2026-10", "accessed=2026-13-01", "accessed=2026-02-30", "accessed=26-10-22", "issued=26", "issued=x", "issued=2021-1-1-1"):
    try:
        m.csl_from_fields([bad])
        raise AssertionError(bad)
    except SystemExit:
        pass
assert m.short_cite(json.dumps({"title": "T", "editor": [person("Silva", "J")], "issued": y(2000)})) == "Silva, 2000"
assert m.clean_csl({"type": "book", "title": "T", "editor": [{"name": "Inst"}], "edition": "2", "genre": "g"})["editor"] == [{"literal": "Inst"}]
assert m.csl_from_fields(["editor=Silva, J; Souza, K"])["editor"][1] == {"family": "Souza", "given": "K"}
assert "100\\% \\& co" in m.to_bibtex({"type": "report", "title": "100% & co"}, "k"), "TeX specials are escaped"
assert r"a\textbackslash{}b" in m.to_bibtex({"type": "report", "title": "a\\b"}, "k"), "backslash is escaped"

# merge: the survivor inherits the citation it lacks
pdf4 = f"{T}/doc4.pdf"
Image.effect_noise((1240, 1754), 90).convert("RGB").save(pdf4, resolution=150)
run("ingest", "--src", pdf4, "--json", f"{T}/mj.json")
sid4 = [l.split("\t")[0] for l in run("list").splitlines() if l.endswith(pdf4)][0]
run("merge", sid4, sid3)
assert run("cite", sid4).startswith("Polack; Thomas, 2020"), "citation lost in merge"
sid3 = sid4
pdf = pdf4

# a redo of the same file keeps its citation; --all exports it
run("ingest", "--src", pdf, "--json", f"{T}/mj.json")
assert "Polack; Thomas, 2020" in run("cite", sid3), "citation lost on redo"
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
assert lst.index("ÂNGELO") < lst.index("MANUAL") < lst.index("ZANETTI"), lst  # no author: sorted by the title's letter
print("ok")
