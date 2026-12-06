"""Citation test for muocr_cite.py and the `cite` command. Standard library only; run:
    python3 -I test_cite.py <repo dir>
"""
import atexit
import contextlib
import http.client
import io
import json
import os
import shutil
import sys
import tempfile

repo = sys.argv[1]
sys.path.insert(0, repo)
import muocr_cite as c  # noqa: E402
import muocr_index as m  # noqa: E402

T = tempfile.mkdtemp()
atexit.register(shutil.rmtree, T, True)
db = f"{T}/i.db"


def run(*argv):
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as out:
        m.main(["--db", db, *argv])
    return out.getvalue()


def abnt(csl):
    return c.reference(json.dumps(csl), "abnt")


def bibtex(csl, key="k"):
    return c.reference(json.dumps(csl), "bibtex", key)


def short(csl):
    return c.short(json.dumps(csl))


def fields(pairs, base=None):
    return json.loads(c.with_fields(None if base is None else json.dumps(base), pairs))


def lookup(raw):
    """The record from_doi keeps out of a doi.org answer."""
    return json.loads(c.from_doi("10.1/x", fetch=lambda url, headers: json.dumps(raw).encode())[0])


def index(name, *texts):
    """Store a document of text blocks under a file that holds `name`; returns its path."""
    path = f"{T}/{name}"
    with open(path, "w") as fh:
        fh.write(name + "".join(texts))
    blocks = [{"page": 1, "block": n, "type": "text", "md": t, "images": []} for n, t in enumerate(texts, 1)]
    m.store(m.connect(db), m.sha256_of(path), os.path.realpath(path), blocks, 1)
    return path


def sid_of(path):
    return [l.split("\t")[0] for l in run("list").splitlines() if l.endswith(path)][0]


pdf = index("doc.pdf", "alfa", "beta")

# search names the file; a citation adds its short form
assert run("search", "alfa").split("\t")[2] == "doc.pdf", run("search", "alfa")
assert "\tcite=\t" in run("list"), "no citation yet"
sid2 = sid_of(pdf)
assert run("cite", sid2).startswith("no citation stored"), run("cite", sid2)

# DOIs on pages 1-2: dash fixed, trailing punctuation dropped, duplicates removed
doi_texts = ("alfa", "beta", "doi: 10.1056/NEJMoa2034577.", "https://doi.org/10.1056/nejmoa2034577")
pdf = index("doc.pdf", *doi_texts)
sid3 = sid_of(pdf)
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
real_get = c.http_get
c.http_get = lambda url, headers: open(f"{repo}/fixtures/doi.crossref.json", "rb").read()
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
assert abnt(g) == ("BRASIL. Ministério da Saúde. **Guia de Vigilância em Saúde**. Ministério da Saúde, 2024. "
                                                "Disponível em: https://x.gov.br/guia. Acesso em: 25 nov. 2026."), abnt(g)
assert abnt({"type": "article-journal", "title": "Qual a dose?", "author": [{"family": "Silva", "given": "A"}],
                  "container-title": "Rev X", "issued": {"date-parts": [[2020]]}}) == "SILVA, A. Qual a dose? **Rev X**, 2020."
# the access date is written once, when the citation is saved, not at every export
run("cite", sid3, "--set", "URL=https://x.gov.br/guia")
assert '"accessed"' in run("cite", sid3, "--csl"), "saving a URL stamps the access date"
org = lookup({"type": "journal-article", "title": "T", "author": [{"name": "World Health Organization"}],
                   "issued": {"date-parts": [[2025]]}})
assert org["author"] == [{"literal": "World Health Organization"}] and abnt(org).startswith("WORLD HEALTH ORGANIZATION. T."), abnt(org)
# a new URL drops the old access date and gets a fresh one
old = fields(["URL=https://a"], {"accessed": {"date-parts": [[2020, 1, 2]]}, "URL": "https://a"})
assert old["accessed"]["date-parts"] == [[2020, 1, 2]]
new = fields(["URL=https://b"], {"accessed": {"date-parts": [[2020, 1, 2]]}, "URL": "https://a"})
assert new["accessed"]["date-parts"] != [[2020, 1, 2]], new
# an institution is cited as `Brasil` in the text; a hand-entered journal name makes it an article
assert short(g) == "Brasil, 2024" and "{brasil2024_x," in bibtex(g, "x"), short(g)
# the type is stored only when --set gives it; without one the output derives it, and a stored one never changes
assert "type" not in fields(["title=T"]) and "type" not in fields(["container-title=BEPA"])
assert fields(["container-title=BEPA"], fields(["type=report"]))["type"] == "report", "a later --set keeps the chosen type"
j = {"title": "T", "container-title": "BEPA"}
assert bibtex(j).startswith("@article{") and '"type": "article-journal"' in c.reference(json.dumps(j), "csl", "k")
assert abnt(j) == "T. **BEPA**, [s. d.].", abnt(j)
assert bibtex({"title": "T"}).startswith("@techreport{") and '"type": "report"' in c.reference(json.dumps({"title": "T"}), "csl", "k")
# editors only: the plain line and BibTeX name them too
ed = {"type": "book", "title": "T", "editor": [{"family": "de Oliveira", "given": "G"}], "issued": {"date-parts": [[2000]]}}
assert c.reference(json.dumps(ed)) == "Oliveira, G de (org.). (2000). T", c.reference(json.dumps(ed))
assert "editor = {de Oliveira, G}" in bibtex(ed) and "author" not in bibtex(ed), bibtex(ed)
assert '"family": "de Oliveira"' in c.reference(json.dumps(ed), "csl", "k"), "CSL keeps the source name"
assert c.reference(json.dumps({**ed, "author": ed["editor"]})).startswith("Oliveira, G de. (2000)"), "authors win over editors"
# the plain and ABNT references write every page range with one hyphen
for page in ("1\u20135", "1--5", "1-5", "1 \u2014 5"):
    art = {"type": "article-journal", "title": "T", "container-title": "R", "page": page}
    assert "p. 1-5" in abnt(art) and c.reference(json.dumps(art)).endswith(":1-5"), (page, abnt(art))
# the real network adapter (c.http_get is still rebound here), with only urlopen replaced
seen = []
def urlopen(req, timeout=None):
    seen.append((req.full_url, req.get_header("Accept"), req.get_header("User-agent"), timeout))
    return contextlib.closing(io.BytesIO(b"body"))
real_urlopen, c.urllib.request.urlopen = c.urllib.request.urlopen, urlopen
assert real_get("https://doi.org/10.1/x", {"Accept": "a/b", "User-Agent": "muocr/1"}) == b"body"
c.urllib.request.urlopen = real_urlopen
assert seen == [("https://doi.org/10.1/x", "a/b", "muocr/1", 10)], seen
# BibTeX page ranges
for page in ("1\u20135", "1--5", "1-5", "1 \u2014 5"):
    assert "pages = {1--5}" in bibtex({"title": "T", "page": page}), page
# a blank family name (spaces after a particle) does not crash
assert abnt({"type": "book", "title": "T", "author": [{"family": "de  ", "given": "A"}]}).startswith("DE, A. ")
try:
    run("cite", sid3, "--abnt", "--bibtex")
    raise AssertionError("two formats accepted")
except SystemExit:
    pass
# Crossref sometimes has no year, or a DataCite record in CSL shape already
assert "issued" not in lookup({"title": "T", "issued": {"date-parts": [[None]]}})
assert "issued" not in lookup({"title": "T", "issued": {"date-parts": [[]]}})
dc = lookup({"type": "dataset", "title": "D", "publisher": "Zenodo", "author": [{"literal": "Lab X"}],
                  "issued": {"date-parts": [[2023, 5]]}, "DOI": "10.5281/zenodo.1", "id": "x", "abstract": "long"})
assert dc["type"] == "dataset" and "abstract" not in dc and abnt(dc).startswith("LAB X. **D**. Zenodo, 2023."), abnt(dc)
many = {"type": "book", "title": "T", "author": [{"family": f"F{i}", "given": "G"} for i in range(4)]}
assert abnt(many).startswith("F0, G *et al.* **T**. [*S. l.: s. n.*], [s. d.]."), abnt(many)
# the rest of NBR 6023 as the skill's references/referencias.md writes it
y = lambda n: {"date-parts": [[n]]}
person = lambda f, g: {"family": f, "given": g}
assert abnt({"type": "article-journal", "title": "T", "author": [person("Pereira", "A")], "container-title": "Rev",
                  "volume": "12", "issue": "3", "page": "112\u2013130", "issued": {"date-parts": [[2024, 9]]}, "DOI": "10.1/x"}) == \
    "PEREIRA, A. T. **Rev**, v. 12, n. 3, p. 112-130, set. 2024. DOI: https://doi.org/10.1/x.", "month and DOI as URL"
bk = {"type": "book", "title": "Comunicação pública: conceitos e práticas", "author": [person("Almeida", "R")], "edition": "2",
      "publisher": "Atlas", "publisher-place": "São Paulo", "issued": y(2021)}
assert abnt(bk) == "ALMEIDA, R. **Comunicação pública**: conceitos e práticas. 2. ed. São Paulo: Atlas, 2021.", abnt(bk)
assert abnt({**bk, "edition": "1"}).count("ed.") == 0, "a first edition is not written"
assert abnt({"type": "book", "title": "T", "issued": y(2000)}) == "T. [*S. l.: s. n.*], 2000.", "print, nothing known"
assert abnt({"type": "book", "title": "T", "publisher": "P", "issued": y(2000)}) == "T. [*S. l.*]: P, 2000."
assert abnt({"type": "webpage", "title": "Pág", "author": [{"literal": "Obs"}], "issued": y(2025), "URL": "https://u",
                  "accessed": {"date-parts": [[2026, 10, 9]]}}) == "OBS. **Pág**. 2025. Disponível em: https://u. Acesso em: 9 out. 2026.", "online: no [S. l.]"
nt = {"type": "report", "title": "A flor roxa do setor", "issued": y(1993)}
assert abnt(nt).startswith("A FLOR roxa do setor. "), "entry by title: first word in capitals, no highlight"
assert short(nt) == "A flor [...], 1993" and short({"title": "Cidades", "issued": y(2020)}) == "Cidades, 2020"
assert short({"title": "T", "issued": {}}) == "T, [s. d.]"
tri = {"title": "T", "issued": y(2021), "author": [person("Silva", "A"), person("Souza", "B"), person("Costa", "C")]}
assert short(tri) == "Silva; Souza; Costa, 2021"
assert short({**tri, "author": tri["author"][:2]}) == "Silva; Souza, 2021"
assert short({**tri, "author": tri["author"] + [person("Lima", "D")]}) == "Silva et al., 2021"
ch = {"type": "chapter", "title": "Jornalismo e verificação", "author": [person("Moura", "T")], "editor": [person("Almeida", "R.")],
      "container-title": "Comunicação pública", "publisher": "Atlas", "publisher-place": "São Paulo", "page": "45-70", "issued": y(2021)}
assert abnt(ch) == ("MOURA, T. Jornalismo e verificação. *In*: ALMEIDA, R. (org.). **Comunicação pública**. "
                         "São Paulo: Atlas, 2021. p. 45-70."), abnt(ch)
ev = {"type": "paper-conference", "title": "Ensino", "author": [person("Nunes", "P")], "event-title": "Congresso X", "event-place": "Belém",
      "publisher": "Intercom", "publisher-place": "São Paulo", "page": "1-15", "issued": y(2024)}
assert abnt(ev) == "NUNES, P. Ensino. *In*: CONGRESSO X, 2024, Belém. **Anais** [...]. São Paulo: Intercom, 2024. p. 1-15.", abnt(ev)
th = {"type": "thesis", "title": "Ética: algoritmos", "author": [person("Cardoso", "L")], "genre": "Dissertação (Mestrado em Comunicação)",
      "publisher": "PUC-Rio", "publisher-place": "Rio de Janeiro", "issued": y(2025)}
assert abnt(th) == ("CARDOSO, L. **Ética**: algoritmos. 2025. Dissertação (Mestrado em Comunicação) – PUC-Rio, Rio de Janeiro, 2025."), abnt(th)
assert abnt({"type": "book", "title": "T", "editor": [person("Silva", "J.")], "publisher": "P", "publisher-place": "L",
                  "issued": y(2000)}).startswith("SILVA, J. (org.). **T**."), "editors only: entry by them"
assert abnt({**bk, "edition": 2, "page": 7}).count("2. ed.") == 1, "edition and page may arrive as numbers"
lg = {"type": "legislation", "title": "Lei nº 13.709, de 14 de agosto de 2018. LGPD", "author": [{"literal": "Brasil"}],
      "container-title": "Diário Oficial da União", "publisher-place": "Brasília, DF", "page": "59", "issued": {"date-parts": [[2018, 8, 15]]}}
assert abnt(lg) == ("BRASIL. Lei nº 13.709, de 14 de agosto de 2018. LGPD. **Diário Oficial da União**, Brasília, DF, p. 59, 15 ago. 2018."), abnt(lg)
assert abnt({**lg, "container-title": "", "publisher": "Presidência", "publisher-place": "Brasília"}).startswith(
    "BRASIL. Lei nº 13.709, de 14 de agosto de 2018. LGPD. Brasília: Presidência, 2018."), "legislation without a journal: no highlight"
assert abnt({**ch, "container-title": ""}) == "MOURA, T. **Jornalismo e verificação**. São Paulo: Atlas, 2021.", "no book: book layout"
# an article without pages takes Crossref's article-number in their place; pages win when both exist
art = {"type": "article-journal", "title": "T", "author": [person("A", "b")], "container-title": "Rev", "volume": "54", "issued": y(2021)}
assert abnt({**art, "article-number": "e07322020"}) == "A, b. T. **Rev**, v. 54, e07322020, 2021."
assert abnt({**art, "article-number": "9", "page": "1-5"}) == "A, b. T. **Rev**, v. 54, p. 1-5, 2021."
assert "eid = {e07322020}" in bibtex({**art, "article-number": "e07322020"}, "k")
asked = []
def crossref(url, headers):
    if "api.crossref.org" in url:
        return b'{"message": {"article-number": "18382"}}'
    return json.dumps({"type": "journal-article", "title": "T", "DOI": "10.1/x", "volume": "11",
                       "author": [{"family": "A", "given": "b"}], "issued": y(2021)}).encode()
assert json.loads(c.from_doi("10.1/x", fetch=crossref)[0])["article-number"] == "18382", "doi.org lacks it; Crossref's API has it"
def paged(url, headers):
    asked.append(url)
    return json.dumps({"type": "journal-article", "title": "T", "page": "1-5", "issued": y(2021)}).encode()
assert "article-number" not in json.loads(c.from_doi("10.1/x", fetch=paged)[0]) and len(asked) == 1, "an article with pages needs no second request"
def half(url, headers):
    if "api.crossref.org" in url:
        raise OSError("offline")
    return crossref(url, headers)
record, notes = c.from_doi("10.1/x", fetch=half)
assert "article-number" not in json.loads(record), "no answer is not an error"
assert "offline" in notes[0], "but the failure is said"
try:
    c.from_doi("10.1/x", fetch=lambda url, headers: (_ for _ in ()).throw(OSError("offline")))
    raise AssertionError("a dead network accepted")
except c.CitationError as e:
    assert "cannot fetch 10.1/x" in str(e), e
# a response cut in the middle is an HTTPException, not an OSError: same message, same note
def cut(url, headers):
    raise http.client.IncompleteRead(b"")
def cut_second(url, headers):
    return cut(url, headers) if "api.crossref.org" in url else crossref(url, headers)
try:
    c.from_doi("10.1/x", fetch=cut)
    raise AssertionError("a cut response accepted")
except c.CitationError as e:
    assert "cannot fetch 10.1/x" in str(e), e
assert "IncompleteRead" in c.from_doi("10.1/x", fetch=cut_second)[1][0]
c.http_get = real_get
# a Portuguese particle goes behind the given name, in the reference and in the call
assert abnt({"type": "book", "title": "T", "author": [person("de Oliveira", "Gabriel Nunes")], "issued": y(2026)}).startswith("OLIVEIRA, Gabriel Nunes de. ")
assert abnt({"type": "book", "title": "T", "author": [person("Dos Santos", "Luiz")], "issued": y(2026)}).startswith("SANTOS, Luiz dos. ")
assert abnt({"type": "book", "title": "T", "author": [person("De", "Ana")], "issued": y(2026)}).startswith("DE, Ana. "), "a bare `De` is the surname"
assert short({"title": "T", "issued": y(2026), "author": [person("de Oliveira", "G")] * 4}) == "Oliveira et al., 2026"
assert abnt({"type": "book", "title": "T", "author": [person("de la Torre", "Maria")]}).startswith("DE LA TORRE, Maria. "), "Spanish `de la` is part of the surname"
# dates by hand: the access day survives its URL in any order; the month of `issued` prints for articles
acc = {"date-parts": [[2026, 10, 22]]}
assert fields(["accessed=2026-10-22", "URL=https://a"])["accessed"] == acc
assert fields(["URL=https://a", "accessed=2026-10-22"])["accessed"] == acc
assert fields(["issued=2021-09"])["issued"] == {"date-parts": [[2021, 9]]}
assert abnt(fields(["title=T", "URL=https://u", "accessed=2026-10-22", "year=2025"])).endswith("Acesso em: 22 out. 2026.")
for bad in ("accessed=2026-10", "accessed=2026-13-01", "accessed=2026-02-30", "accessed=26-10-22", "issued=26", "issued=x", "issued=2021-1-1-1"):
    try:
        c.with_fields(None, [bad])
        raise AssertionError(bad)
    except c.CitationError:
        pass
assert short({"title": "T", "editor": [person("Silva", "J")], "issued": y(2000)}) == "Silva, 2000"
assert lookup({"type": "book", "title": "T", "editor": [{"name": "Inst"}], "edition": "2", "genre": "g"})["editor"] == [{"literal": "Inst"}]
assert fields(["editor=Silva, J; Souza, K"])["editor"][1] == {"family": "Souza", "given": "K"}
assert "100\\% \\& co" in bibtex({"type": "report", "title": "100% & co"}, "k"), "TeX specials are escaped"
assert r"a\textbackslash{}b" in bibtex({"type": "report", "title": "a\\b"}, "k"), "backslash is escaped"

# save_record without a terminal: the lookup and the answer are passed in
saved = index("save.pdf", "gama")
sid5, con = sid_of(saved), m.connect(db)
shown = []
def answer(yes):
    return lambda record, notes: shown.append(record) or yes
def refused(**kw):
    try:
        m.save_record(con, sid5, confirm=answer(True), **kw)
    except c.CitationError as e:
        return str(e)
    raise AssertionError(f"accepted {kw}")
def offline(url, headers):
    raise AssertionError("the network was used")
assert m.save_record(con, sid5, doi="10.1/x", confirm=answer(False), fetch=paged) is None
assert con.execute("SELECT bib FROM docs WHERE short_id=?", (sid5,)).fetchone()[0] is None, "refused, yet saved"
assert "year must be a number" in refused(doi="10.1/x", fields=["year=abc"], fetch=offline)
m.save_record(con, sid5, doi="10.1/x", confirm=answer(True), fetch=paged)
rec = m.save_record(con, sid5, doi="10.1/x", fields=["title=MINE"], confirm=answer(True), fetch=paged)  # a pure lookup is replaceable
assert json.loads(rec)["title"] == "MINE" and shown[-1] == rec, "the question shows what is saved"
assert "has hand-set fields" in refused(doi="10.1/x", fetch=offline), "a hand fix on a lookup is protected"
assert m.save_record(con, sid5, doi="10.1/x", force=True, confirm=answer(True), fetch=paged)

# merge: the survivor inherits the citation it lacks
pdf4 = index("doc4.pdf", *doi_texts)
sid4 = sid_of(pdf4)
run("merge", sid4, sid3)
assert run("cite", sid4).startswith("Polack; Thomas, 2020"), "citation lost in merge"
sid3 = sid4

# a redo of the same file keeps its citation; --all exports it
index("doc4.pdf", *doi_texts)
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

# without a terminal and without --yes nothing is saved; Ctrl-D at the question is a no
c.http_get = paged
for tty in (False, True):
    sys.stdin = type("S", (io.StringIO,), {"isatty": lambda self, tty=tty: tty})("")
    lone = sid_of(index(f"lone{int(tty)}.pdf", f"delta{int(tty)}"))
    try:
        run("cite", lone, "--doi", "10.1/x")
        raise AssertionError("saved without an answer")
    except SystemExit as e:
        assert ("not saved" if tty else "not a terminal") in str(e), e
    assert run("cite", lone).startswith("no citation stored")
sys.stdin, c.http_get = real_stdin, real_get

# a write from elsewhere while the question is open is not overwritten
def meanwhile(record, notes):
    m.save_record(m.connect(db), lone, fields=["title=HAND"], confirm=None)
    return True
try:
    m.save_record(con, lone, doi="10.1/x", confirm=meanwhile, fetch=paged)
    raise AssertionError("overwrote a concurrent --set")
except c.CitationError as e:
    assert "changed or was removed" in str(e), e
assert "HAND" in run("cite", lone)

# merge: a manual record wins over the survivor's pure lookup, never the other way
def pair(name):
    looked, hand = (sid_of(index(f"{name}{k}.pdf", f"{name}{k}")) for k in "ab")
    m.save_record(con, looked, doi="10.1/x", confirm=answer(True), fetch=paged)
    m.save_record(con, hand, fields=["title=HAND"], confirm=None)
    return looked, hand
looked, hand = pair("m1")
run("merge", looked, hand)
assert "HAND" in run("cite", looked), "the hand-set record was lost in merge"
looked, hand = pair("m2")
run("merge", hand, looked)
assert "HAND" in run("cite", hand)

# the question goes to stderr, so `muocr cite ... > ref.txt` still shows it
c.http_get, sys.stdin = paged, type("S", (io.StringIO,), {"isatty": lambda self: True})("y\n")
with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
    m.main(["--db", db, "cite", sid_of(index("redir.pdf", "epsilon")), "--doi", "10.1/x"])
assert "[y/N]" in err.getvalue() and "[y/N]" not in out.getvalue(), (out.getvalue(), err.getvalue())
sys.stdin, c.http_get = real_stdin, real_get
print("ok")
