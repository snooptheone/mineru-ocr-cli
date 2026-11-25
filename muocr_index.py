"""Local index for muocr: MinerU middle_json -> SQLite.

One FTS5 row per block (page/block locators), figures stored as BLOBs outside the FTS table.
Block numbers are positions in the page (1-based), not MinerU's `index`, which may be missing.
Only `ingest` needs mineru/docvortex; the other commands use the standard library.
"""
import argparse
import base64
import hashlib
import html
import json
import os
import re
import sqlite3
import struct
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs(
  sha256 TEXT PRIMARY KEY, short_id TEXT UNIQUE NOT NULL, path TEXT, pages INT, parsed_at TEXT, sketch BLOB);
CREATE TABLE IF NOT EXISTS aliases(sha256 TEXT PRIMARY KEY, doc TEXT NOT NULL);  -- file content merged into doc
CREATE TABLE IF NOT EXISTS blocks(
  sha256 TEXT NOT NULL, page INT NOT NULL, block INT NOT NULL, type TEXT, md TEXT,
  PRIMARY KEY(sha256, page, block));
CREATE VIRTUAL TABLE IF NOT EXISTS blocks_fts USING fts5(
  text, sha256 UNINDEXED, page UNINDEXED, block UNINDEXED, tokenize='unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS images(
  sha256 TEXT NOT NULL, page INT NOT NULL, block INT NOT NULL, mime TEXT, data BLOB,
  PRIMARY KEY(sha256, page, block));
"""
SKETCH_K = 256   # a document is summarised by its 256 smallest shingle hashes
SIMILAR = 0.9    # report an indexed document at least this similar to a new one
LOCATOR = re.compile(r"^doc:([0-9a-f]+)/page:([1-9]\d*)(?:/block:([1-9]\d*))?$")


def connect(db):
    try:
        os.makedirs(os.path.dirname(os.path.abspath(db)), exist_ok=True)
        con = sqlite3.connect(db, timeout=30)
        con.execute("PRAGMA journal_mode=WAL")  # readers do not block the writer; keep the db on a local disk
    except (OSError, sqlite3.Error) as e:
        sys.exit(f"error: cannot open the index {db}: {e}")
    try:
        con.executescript(SCHEMA)
    except sqlite3.OperationalError as e:
        sys.exit(f"error: cannot create the index ({e}); this Python's SQLite needs FTS5")
    have = {r[1] for r in con.execute("PRAGMA table_info(docs)")}
    for col in ("pages INT", "sketch BLOB", "bib TEXT", "bib_src TEXT"):  # bib = CSL-JSON, bib_src = where it came from
        if col.split()[0] not in have:  # index made before this column existed
            con.execute(f"ALTER TABLE docs ADD COLUMN {col}")
    return con


TABLE_TAG = re.compile(r"</?(?:table|thead|tbody|tfoot|tr|td|th|caption|colgroup|col|br)\b[^>]*>", re.I)


def plain_text(md):
    """Text for the FTS column: no table tags, no figure placeholders. A lone `<` or `>` in prose stays."""
    md = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", md)
    return " ".join(html.unescape(TABLE_TAG.sub(" ", md)).split())


def sketch_of(blocks):
    """Bottom-k sketch of the document text: the SKETCH_K smallest hashes of its 4-word shingles."""
    text = unicodedata.normalize("NFKD", " ".join(plain_text(b["md"]) for b in blocks).lower())
    words = re.findall(r"\w+", "".join(c for c in text if not unicodedata.combining(c)))
    hashes = {int.from_bytes(hashlib.blake2b(" ".join(words[i:i + 4]).encode(), digest_size=8).digest(), "big")
              for i in range(max(len(words) - 3, 0))}
    return sorted(hashes)[:SKETCH_K]


def similarity(a, b):
    """Estimated Jaccard similarity (0..1) of two sketches; exact when both hold every shingle."""
    union = sorted(set(a) | set(b))[:SKETCH_K]
    both = set(a) & set(b)
    return sum(h in both for h in union) / len(union) if union else 0.0


def similar_docs(con, sha, threshold=SIMILAR):
    """Other indexed documents whose text is at least `threshold` similar: [(score, short_id, pages, path)]."""
    row = con.execute("SELECT sketch FROM docs WHERE sha256=?", (sha,)).fetchone()
    if not row or not row[0]:
        return []
    mine = struct.unpack(f">{len(row[0]) // 8}Q", row[0])
    out = []
    for sid, pages, path, blob in con.execute("SELECT short_id, pages, path, sketch FROM docs WHERE sha256!=?", (sha,)):
        if blob:
            score = similarity(mine, struct.unpack(f">{len(blob) // 8}Q", blob))
            if score >= threshold:
                out.append((score, sid, pages, path))
    return sorted(out, reverse=True)


def drop(con, sha):
    """Delete a document and everything stored for it."""
    for t in ("blocks", "blocks_fts", "images", "docs"):
        con.execute(f"DELETE FROM {t} WHERE sha256=?", (sha,))


def purge(con, sha):
    """Drop a document and the aliases that point to it."""
    drop(con, sha)
    con.execute("DELETE FROM aliases WHERE doc=?", (sha,))


def store(con, sha, path, blocks, pages):
    """Index a whole document, replacing what was stored for it. `pages` is the number of parsed pages.

    blocks: dicts {page, block, type, md, images: [(mime, bytes)]}.
    A document with the same path but another sha256 is an older version of the file: it is dropped.
    """
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with con:
        for (old,) in con.execute("SELECT sha256 FROM docs WHERE path=? AND sha256!=?", (path, sha)).fetchall():
            purge(con, old)
        con.execute("DELETE FROM aliases WHERE sha256=?", (sha,))  # scanned again: no longer just an alias
        row = con.execute("SELECT short_id, bib, bib_src FROM docs WHERE sha256=?", (sha,)).fetchone()
        bib = row[1:] if row else (None, None)  # a redo (-f -i) keeps the citation
        if row:
            sid = row[0]
        else:
            n = 7
            while con.execute("SELECT 1 FROM docs WHERE short_id=?", (sha[:n],)).fetchone():
                n += 1
            sid = sha[:n]
        drop(con, sha)
        sk = sketch_of(blocks)
        con.execute("INSERT INTO docs(sha256, short_id, path, pages, parsed_at, sketch, bib, bib_src) "
                    "VALUES(?,?,?,?,?,?,?,?)", (sha, sid, path, pages, now, struct.pack(f">{len(sk)}Q", *sk), *bib))
        for b in blocks:
            con.execute("INSERT INTO blocks VALUES(?,?,?,?,?)", (sha, b["page"], b["block"], b["type"], b["md"]))
            text = plain_text(b["md"])
            if text:
                con.execute("INSERT INTO blocks_fts VALUES(?,?,?,?)", (text, sha, b["page"], b["block"]))
            for mime, data in b["images"]:  # one figure per block (the schema allows one); the last wins
                con.execute("INSERT OR REPLACE INTO images VALUES(?,?,?,?,?)", (sha, b["page"], b["block"], mime, data))
    return sid


def search(con, query, limit=10, doc=None):
    terms = re.findall(r"\w+", query)
    if not terms:
        return []
    match = " ".join(f'"{t}"' for t in terms) + "*"  # last word matches as a prefix
    sql = ("SELECT d.short_id, f.page, f.block, b.type, snippet(blocks_fts, 0, '[', ']', '...', 14), d.path, d.bib "
           "FROM blocks_fts f JOIN docs d ON d.sha256=f.sha256 "
           "JOIN blocks b ON b.sha256=f.sha256 AND b.page=f.page AND b.block=f.block "
           "WHERE blocks_fts MATCH ?" + (" AND d.short_id=?" if doc else "") + " ORDER BY rank LIMIT ?")
    args = (match, doc, limit) if doc else (match, limit)
    return [(f"doc:{s}/page:{p}/block:{b}", t, doc_label(path, bib), " ".join(sn.split()))
            for s, p, b, t, sn, path, bib in con.execute(sql, args)]


def read(con, locator, image_out=None):
    m = LOCATOR.match(locator)
    if not m:
        sys.exit(f"error: bad locator {locator!r} (want doc:ID/page:N[/block:M])")
    sid, page, block = m.group(1), int(m.group(2)), m.group(3)
    doc = con.execute("SELECT sha256 FROM docs WHERE short_id=?", (sid,)).fetchone()
    if not doc:
        sys.exit(f"error: no indexed document {sid}")
    sha = doc[0]
    if image_out:
        if block is None:
            sys.exit("error: --image needs a block locator")
        img = con.execute("SELECT mime, data FROM images WHERE sha256=? AND page=? AND block=?",
                          (sha, page, int(block))).fetchone()
        if not img:
            sys.exit(f"error: no stored image at {locator}")
        with open(image_out, "wb") as f:
            f.write(img[1])
        return f"wrote {image_out} ({img[0]}, {len(img[1])} bytes)"
    sql = "SELECT md FROM blocks WHERE sha256=? AND page=?" + (" AND block=?" if block else "") + " ORDER BY block"
    rows = con.execute(sql, (sha, page) + ((int(block),) if block else ())).fetchall()
    if not rows:
        sys.exit(f"error: nothing indexed at {locator}")
    text = "\n\n".join(r[0] for r in rows if r[0])
    return text.replace("](page:", f"](doc:{sid}/page:")  # figure placeholders become full locators


def listing(con):
    q = ("SELECT d.short_id, d.pages, "
         "(SELECT COUNT(*) FROM blocks b WHERE b.sha256=d.sha256), "
         "(SELECT COUNT(*) FROM images i WHERE i.sha256=d.sha256), "
         "(SELECT COUNT(*) FROM aliases a WHERE a.doc=d.sha256), d.path, d.bib FROM docs d ORDER BY d.parsed_at DESC")
    return [f"{s}\tpages={p}\tblocks={b}\timages={i}\taliases={al}\tcite={short_cite(bib) if bib else ''}\t{path}"
            for s, p, b, i, al, path, bib in con.execute(q)]


def status(con, sha, path):
    """One line: `indexed doc:ID ...` or `not-indexed` (plus a `stale` line if this path holds another version).

    A file whose content was merged into another document (see `merge`) reports that document, with `alias=yes`.
    """
    q = ("SELECT d.short_id, d.pages, (SELECT COUNT(*) FROM blocks b WHERE b.sha256=d.sha256), "
         "(SELECT COUNT(*) FROM images i WHERE i.sha256=d.sha256), d.parsed_at, d.path FROM docs d WHERE d.sha256=?")
    row = con.execute(q, (sha,)).fetchone()
    alias = ""
    if not row:
        target = con.execute("SELECT doc FROM aliases WHERE sha256=?", (sha,)).fetchone()
        row = con.execute(q, (target[0],)).fetchone() if target else None
        alias = " alias=yes"
    if row:
        return "indexed doc:{} pages={} blocks={} images={} parsed={} path={}".format(*row) + alias
    old = con.execute("SELECT short_id FROM docs WHERE path=?", (path,)).fetchone()
    return "not-indexed" + (f"\nstale doc:{old[0]} is this path with other content" if old else "")


def merge(con, keep_id, drop_id):
    """Declare two indexed documents the same file: keep one, remember the other's content hash as an alias."""
    if keep_id == drop_id:
        sys.exit("error: KEEP_ID and DROP_ID are the same document")
    shas = []
    for sid in (keep_id, drop_id):
        row = con.execute("SELECT sha256 FROM docs WHERE short_id=?", (sid,)).fetchone()
        if not row:
            sys.exit(f"error: no indexed document {sid}")
        shas.append(row[0])
    keep, gone = shas
    with con:
        con.execute("UPDATE docs SET bib=(SELECT bib FROM docs WHERE sha256=?), bib_src=(SELECT bib_src FROM docs WHERE sha256=?) "
                    "WHERE sha256=? AND bib IS NULL", (gone, gone, keep))  # the survivor inherits a citation it lacks
        drop(con, gone)
        con.execute("UPDATE aliases SET doc=? WHERE doc=?", (keep, gone))  # earlier aliases follow the survivor
        con.execute("INSERT OR REPLACE INTO aliases VALUES(?,?)", (gone, keep))


def forget(con, sid):
    doc = con.execute("SELECT sha256 FROM docs WHERE short_id=?", (sid,)).fetchone()
    if not doc:
        sys.exit(f"error: no indexed document {sid}")
    with con:
        purge(con, doc[0])


# ---- bibliography: one CSL-JSON object per document (docs.bib) ----

DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")  # Crossref's pattern, unanchored for scanning text
CSL_ACCEPT = "application/vnd.citationstyles.csl+json"


def doc_label(path, bib):
    """File name for search output, plus the short citation when the document has one."""
    name = os.path.basename(path or "") or "?"
    return f"{name} ({short_cite(bib)})" if bib else name


def _year(csl):
    try:
        return str(csl["issued"]["date-parts"][0][0] or "") or None
    except (KeyError, IndexError, TypeError):
        return None


_PARTICLES = ("de", "da", "do", "dos", "das")


def _name(a):
    """(family, given) of a person with a Portuguese particle moved behind the given name, as the references of the
    guides do it: Crossref's `de Oliveira, Gabriel` -> `Oliveira, Gabriel de` (`SANTOS, Luiz dos`, not `DOS SANTOS`)."""
    family, given = a.get("family", ""), a.get("given", "")
    first, _, rest = family.partition(" ")
    if rest and first.lower() in _PARTICLES and rest.split()[0].lower() not in ("la", "las", "los", "le"):  # `de la Torre` stays whole
        return rest, f"{given} {first.lower()}".strip()
    return family, given


def _author_names(csl):
    # `Brasil. Ministério da Saúde` is cited in the text as `Brasil`; the full name stays in the reference
    people = csl.get("author") or csl.get("editor") or []  # a book with editors only is cited by them
    return [(a.get("literal") or "").partition(". ")[0] or _name(a)[0] or a.get("name") or "" for a in people]


_ARTICLES = {"a", "o", "as", "os", "um", "uma", "uns", "umas"}


def _lead_words(title):
    """The words an entry by title starts with: the first one, plus the next when the first is an article (`A flor`)."""
    w = title.split()
    return w[:2] if len(w) > 1 and w[0].lower() in _ARTICLES else w[:1]


def short_cite(bib):
    """NBR 10520 call, without the parentheses: `Brasil, 2024` / `Polack; Thomas, 2020` / `Smith et al., 2020`
    (4 or more authors) / `A flor [...], 2021` (no author: first word of the title)."""
    csl = json.loads(bib)
    names = [n for n in _author_names(csl) if n]
    if names:
        who = "; ".join(names) if len(names) <= 3 else f"{names[0]} et al."
    else:
        title, lead = (csl.get("title") or "?"), _lead_words(csl.get("title") or "?")
        who = " ".join(lead) + (" [...]" if len(title.split()) > len(lead) else "")
    return f"{who}, {_year(csl) or '[s. d.]'}"


def fmt_reference(csl):
    """One plain-text reference line; enough to paste, not a full style engine (use pandoc --citeproc for that)."""
    names = []
    for a in csl.get("author", []):
        names.append(a["literal"] if a.get("literal") else f"{a.get('family', '')}, {a.get('given', '')}".strip(", "))
    parts = ["; ".join(names), f"({_year(csl) or 's.d.'})", csl.get("title", ""), csl.get("container-title") or csl.get("publisher", "")]
    vol = csl.get("volume", "")
    if csl.get("issue"):
        vol += f"({csl['issue']})"
    if csl.get("page"):
        vol += f":{csl['page']}"
    parts.append(vol)
    for k, label in (("DOI", "doi:"), ("URL", "")):
        if csl.get(k):
            parts.append(label + csl[k])
    return ". ".join(p.strip().rstrip(".") for p in parts if p and p.strip())


def to_bibtex(csl, key):
    kind = {"article-journal": "article", "book": "book", "report": "techreport", "chapter": "incollection",
            "thesis": "phdthesis"}.get(csl.get("type"), "misc")
    authors = " and ".join(f"{{{a['literal']}}}" if a.get("literal") else f"{a.get('family', '')}, {a.get('given', '')}"
                           for a in csl.get("author", []))
    fields = {"author": authors, "title": csl.get("title"), "year": _year(csl), "volume": csl.get("volume"),
              "number": csl.get("issue") or (csl.get("number") if kind == "techreport" else None),
              "pages": (csl.get("page") or "").replace("-", "--") or None, "eid": csl.get("article-number"), "doi": csl.get("DOI"), "url": csl.get("URL"),
              "journal" if kind == "article" else "booktitle" if kind == "incollection" else "howpublished":
                  csl.get("container-title"),
              "institution" if kind == "techreport" else "publisher": csl.get("publisher")}
    esc = lambda k, v: v if k in ("doi", "url") else re.sub(r"[\\&%_#$]", lambda x: r"\textbackslash{}" if x.group() == "\\" else "\\" + x.group(), v)  # TeX specials
    body = ",\n".join(f"  {k} = {{{esc(k, str(v))}}}" for k, v in fields.items() if v)
    return f"@{kind}{{{key},\n{body}\n}}"


_MESES = ["jan.", "fev.", "mar.", "abr.", "maio", "jun.", "jul.", "ago.", "set.", "out.", "nov.", "dez."]


def _abnt_author(a):
    if a.get("literal"):  # an institution: `Brasil. Ministério da Saúde` -> `BRASIL. Ministério da Saúde`
        head, dot, rest = a["literal"].partition(". ")
        return head.upper() + dot + rest
    family, given = _name(a)
    return f"{family.upper()}, {given}".strip(", ")


def _people(lst):
    """Up to 3 names in full; more than 3: the first and *et al.* (the norm allows both)."""
    names = [_abnt_author(a) for a in lst]
    return "; ".join(names) if len(names) <= 3 else names[0] + " *et al.*"


def _accessed(csl):
    try:
        y, m, d = csl["accessed"]["date-parts"][0]
        return d, _MESES[m - 1], y
    except (KeyError, IndexError, TypeError, ValueError):
        now = datetime.now()
        return now.day, _MESES[now.month - 1], now.year  # a citation saved before `accessed` existed


def _abnt_date(csl, day=False):
    """`2024`, `set. 2024` (month known) or `15 set. 2024` (day wanted and known); `[s. d.]` without a year."""
    try:
        parts = csl["issued"]["date-parts"][0]
    except (KeyError, IndexError, TypeError):
        return "[s. d.]"
    if not parts or not parts[0]:
        return "[s. d.]"
    out = [str(parts[0])]
    if len(parts) > 1 and parts[1] and 1 <= parts[1] <= 12:
        out.insert(0, _MESES[parts[1] - 1])
        if day and len(parts) > 2 and parts[2]:
            out.insert(0, str(parts[2]))
    return " ".join(out)


def _title_entry(title):
    """An entry by title: the first word in capitals (with the next one when the first is an article), no highlight."""
    w, n = title.split(), len(_lead_words(title))
    return " ".join([x.upper() for x in w[:n]] + w[n:])


def _abnt_title(title):
    """Only the title is highlighted, not the subtitle after the colon."""
    main, sep, sub = title.partition(": ")
    return f"**{main}**{sep}{sub}"


def _imprint(csl, year, online):
    """`Place: Publisher, year`. What is missing is flagged for a printed work (`[S. l.]`, `[s. n.]`) and left out online."""
    place, pub = csl.get("publisher-place"), csl.get("publisher")
    if place and pub:
        head = f"{place}: {pub}"
    elif place:
        head = place if online else f"{place}: [*s. n.*]"
    elif pub:
        head = pub if online else f"[*S. l.*]: {pub}"
    else:
        head = "" if online else "[*S. l.: s. n.*]"
    return f"{head}, {year}" if head else year


def to_abnt(csl):
    """ABNT NBR 6023 reference. `**bold**` is the highlighted title, `*italic*` the Latin expressions (*In*, *et al.*, [*S. l.*]).
    Models: journal article, book chapter, conference paper, thesis, legislation; everything else (guides, reports, books,
    web pages, datasets) takes the book layout. Set `publisher-place`, `edition`, `editor`, `genre` and `event-title`
    where they apply."""
    typ, title = csl.get("type"), csl.get("title", "")
    authors, editors = csl.get("author") or [], csl.get("editor") or []
    online = bool(csl.get("DOI") or csl.get("URL"))  # [S. l.] is for printed works; online the place may be left out
    who = _people(authors) if authors else _people(editors) + " (org.)" if editors else ""
    by_title = not who
    ed = _people(editors) + " (org.)" if editors else ""
    year = _year(csl) or "[s. d.]"
    pages = f"p. {str(csl['page']).replace('–', '-')}" if csl.get("page") else str(csl.get("article-number", ""))  # e-location replaces the pages
    edition = str(csl.get("edition", ""))  # a source may send the number as a number
    shown = _title_entry(title) if by_title else title  # an entry by title has no highlight
    edition = f"{edition}. ed." if edition.isdigit() and edition != "1" else "" if edition == "1" else edition
    container = csl.get("container-title", "")
    if typ == "article-journal" or (typ == "legislation" and container):
        where = ", ".join(x for x in (f"**{container}**" if container else "", csl.get("publisher-place", ""),
                                      f"v. {csl['volume']}" if csl.get("volume") else "",
                                      f"n. {csl['issue']}" if csl.get("issue") else "", pages,
                                      _abnt_date(csl, day=typ == "legislation")) if x)
        parts = [who, shown, where]
    elif typ == "chapter" and container:
        parts = [who, shown,
                 "*In*: " + (ed + ". " if ed else "") + _abnt_title(container), edition, _imprint(csl, year, online), pages]
    elif typ == "paper-conference":
        ev = csl.get("event-title")
        event = ", ".join(x for x in (ev.upper() if ev else "", _year(csl) or "", csl.get("event-place", "")) if x) if ev else ""
        parts = [who, shown,
                 "*In*: " + (event + ". " if event else "") + (_abnt_title(container) if container else "**Anais** [...]"),
                 edition, _imprint(csl, year, online), pages]
    elif typ == "thesis" and csl.get("genre"):
        bits = ", ".join(x for x in (csl.get("publisher", ""), csl.get("publisher-place") or ("" if online else "[*S. l.*]"), year) if x)
        parts = [who, shown if by_title else _abnt_title(title), year, f"{csl['genre']} – {bits}"]
    else:
        t = shown if by_title or typ == "legislation" else _abnt_title(title)
        parts = [who, t + (f". {csl['number']}" if csl.get("number") else ""), edition, _imprint(csl, year, online)]
    tail = ""
    if csl.get("DOI"):
        tail = f" DOI: {csl['DOI'] if csl['DOI'].startswith('http') else 'https://doi.org/' + csl['DOI']}."
    elif csl.get("URL"):
        tail = f" Disponível em: {csl['URL']}. Acesso em: {' '.join(map(str, _accessed(csl)))}."
    end = lambda p: p if p.rstrip("*")[-1:] in (".", "?", "!") else p + "."  # "Qual a dose?" takes no period
    return " ".join(end(p.strip()) for p in parts if p and p.strip()) + tail


def render(csl, sid, fmt):
    if fmt == "abnt":
        return to_abnt(csl)
    if fmt == "bibtex":
        return to_bibtex(csl, cite_key(csl, sid))
    return {**csl, "id": cite_key(csl, sid)}  # csl: the document's key always wins


def cite_key(csl, sid):
    names = [n for n in _author_names(csl) if n]
    base = re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", names[0] if names else "doc").encode("ascii", "ignore").decode().lower())
    return f"{base or 'doc'}{_year(csl) or ''}_{sid}"  # the doc id keeps keys unique


def detect_dois(con, sid, pages=2):
    """DOIs printed on the first pages of an indexed document, in order, without duplicates. Offline."""
    row = con.execute("SELECT sha256 FROM docs WHERE short_id=?", (sid,)).fetchone()
    if not row:
        sys.exit(f"error: no indexed document {sid}")
    found = []
    for (md,) in con.execute("SELECT md FROM blocks WHERE sha256=? AND page<=? ORDER BY page, block", (row[0], pages)):
        text = html.unescape(md or "").translate({0x2010: "-", 0x2011: "-", 0x2012: "-", 0x2013: "-", 0x2014: "-"})
        for m in DOI_RE.findall(text):
            doi = m.rstrip(".,;:-_")
            while doi.endswith(")") and doi.count(")") > doi.count("("):
                doi = doi[:-1]
            if doi.lower() not in (d.lower() for d in found):
                found.append(doi)
    return found


CSL_KEEP = ("type", "title", "author", "issued", "container-title", "volume", "issue", "page", "DOI", "URL",
            "publisher", "ISSN", "ISBN", "number", "publisher-place", "edition", "editor", "genre", "event-title",
            "event-place")
CSL_TYPES = {"journal-article": "article-journal", "book-chapter": "chapter", "posted-content": "article",
             "proceedings-article": "paper-conference", "dissertation": "thesis", "monograph": "book",
             "reference-book": "book", "report-component": "report", "standard": "standard"}


def clean_csl(raw):
    """doi.org answers with Crossref's whole record (affiliations, reference list, Crossref-only types).
    Keep the citation fields and map the type to CSL's vocabulary."""
    csl = {k: raw[k] for k in CSL_KEEP if raw.get(k)}
    csl["type"] = CSL_TYPES.get(csl.get("type"), csl.get("type", "article"))
    # an institution comes as {"name": ...} (Crossref) and is stored as {"literal": ...}
    for role in ("author", "editor"):
        if role in csl:
            csl[role] = [{"literal": a["name"]} if a.get("name") and not a.get("family") else
                         {k: a[k] for k in ("family", "given", "literal") if a.get(k)} for a in csl[role]]
    csl.setdefault("author", [])
    if not _year(csl):  # [[null]], [[]] or no year at all
        csl.pop("issued", None)
    return csl


def fetch_csl(doi):
    """CSL-JSON for a DOI from doi.org (Crossref, DataCite, mEDRA). Only the DOI leaves the machine."""
    mail = os.environ.get("MUOCR_MAILTO")
    ua = "muocr/1" + (f" (mailto:{mail})" if mail else "")
    req = urllib.request.Request("https://doi.org/" + urllib.parse.quote(doi, safe="/()"),
                                 headers={"Accept": CSL_ACCEPT, "User-Agent": ua})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            csl = clean_csl(json.loads(r.read().decode("utf-8")))
    except urllib.error.HTTPError as e:
        sys.exit(f"error: doi.org answered {e.code} for {doi} ({'DOI not found; check the OCR digits' if e.code == 404 else 'no metadata'})")
    except (urllib.error.URLError, OSError, ValueError) as e:
        sys.exit(f"error: cannot fetch {doi}: {e}")
    if csl.get("type") == "article-journal" and not csl.get("page") and (num := fetch_article_number(doi, ua)):
        csl["article-number"] = num
    return csl


def fetch_article_number(doi, ua):
    """Crossref's `article-number` (the e-location: `e07322020`, `18382`) of an article that has no pages. doi.org's CSL
    leaves it out, so ask Crossref's API. Best effort: no number is a normal answer."""
    req = urllib.request.Request("https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="/()"), headers={"User-Agent": ua})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return str(json.loads(r.read().decode("utf-8")).get("message", {}).get("article-number") or "")
    except (urllib.error.URLError, OSError, ValueError) as e:
        print(f"note: no article-number for {doi}: {e}", file=sys.stderr)  # a failed lookup is not "the article has none"
        return ""


def _date_parts(key, v):
    """`2026-10-22` (or `2021-09`, `2021` for `issued`) as CSL date-parts; `accessed` needs the whole day."""
    try:
        p = [int(x) for x in v.split("-")]
        if not 1 <= len(p) <= 3 or not 1000 <= p[0] <= 9999 or (key == "accessed" and len(p) != 3):
            raise ValueError
        datetime(*p, *[1] * (3 - len(p)))  # checks the month and the day
    except (ValueError, TypeError):
        sys.exit(f"error: {key} wants YYYY-MM-DD{'' if key == 'accessed' else ' (month and day optional)'}, got {v!r}")
    return p


def csl_from_fields(pairs, base=None):
    """Build/update CSL-JSON from `key=value` strings. `author` is `Family, Given; Family2, Given2`, or one name with no comma
    (an institution: stored as a literal). `year` becomes `issued`; `issued` and `accessed` take a date (`2026-10-22`)."""
    csl = dict(base or {})
    for kv in pairs:
        k, sep, v = kv.partition("=")
        if not sep or not k.strip() or not v.strip():
            sys.exit(f"error: --set wants key=value, got {kv!r}")
        k, v = k.strip(), v.strip()
        if k == "year":
            if not v.isdigit():
                sys.exit(f"error: year must be a number, got {v!r}")
            csl["issued"] = {"date-parts": [[int(v)]]}
        elif k in ("issued", "accessed"):
            csl[k] = {"date-parts": [_date_parts(k, v)]}
        elif k in ("author", "editor"):
            csl[k] = [{"family": n.split(",")[0].strip(), "given": n.partition(",")[2].strip()} if "," in n
                             else {"literal": n.strip()} for n in v.split(";") if n.strip()]
        else:
            if k == "URL" and csl.get("URL") != v and not any(kv.startswith("accessed=") for kv in pairs):
                csl.pop("accessed", None)  # the access date belongs to the old URL
            csl[k] = v
    if csl.get("container-title") and csl.get("type") == "report" and not any(kv.startswith("type=") for kv in pairs):
        csl["type"] = "article-journal"  # a journal name without a type is an article, not a report
    return csl


def set_bib(con, sid, csl, src):
    if csl.get("URL") and "accessed" not in csl:  # ABNT wants the day the source was read, not the day of the export
        t = datetime.now()
        csl = {**csl, "accessed": {"date-parts": [[t.year, t.month, t.day]]}}
    with con:
        n = con.execute("UPDATE docs SET bib=?, bib_src=? WHERE short_id=?",
                        (json.dumps(csl, ensure_ascii=False), src, sid)).rowcount
    if not n:
        sys.exit(f"error: no indexed document {sid}")


def cite(con, a):
    row = con.execute("SELECT bib, bib_src FROM docs WHERE short_id=?", (a.id,)).fetchone()
    if not row:
        sys.exit(f"error: no indexed document {a.id}")
    bib, src = row
    if a.detect:
        dois = detect_dois(con, a.id)
        return "\n".join(dois) if dois else "no DOI on pages 1-2 (use --set for a document without one)"
    if a.doi or a.set:
        if bib and src == "manual" and a.doi and not a.force:
            sys.exit("error: this citation was entered by hand; -f to replace it with the DOI lookup")
        if a.doi:
            csl = fetch_csl(re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:)", "", a.doi.strip(), flags=re.I))
            print(f"found: {fmt_reference(csl)}", file=sys.stderr)
            if not a.yes:
                if not sys.stdin.isatty():
                    sys.exit("error: not a terminal; check the line above and rerun with --yes")
                if input("save for doc:%s? [y/N] " % a.id).strip().lower() not in ("y", "s", "yes", "sim"):
                    sys.exit("not saved")
            csl = csl_from_fields(a.set or [], csl)  # --set can fix a field the lookup got wrong
            set_bib(con, a.id, csl, "doi")
        else:
            set_bib(con, a.id, csl_from_fields(a.set, json.loads(bib) if bib else {"type": "report"}), "manual")
        bib = con.execute("SELECT bib FROM docs WHERE short_id=?", (a.id,)).fetchone()[0]
    if not bib:
        return f"no citation stored for doc:{a.id}; try `muocr cite {a.id} --detect`, then `--doi DOI`, or `--set title=... --set year=...`"
    csl = json.loads(bib)
    fmt = "abnt" if a.abnt else "bibtex" if a.bibtex else "csl" if a.csl else None
    if fmt:
        out = render(csl, a.id, fmt)
        return out if fmt != "csl" else json.dumps(out, ensure_ascii=False, indent=2)
    return f"{short_cite(bib)}\n{fmt_reference(csl)}"


def cite_all(con, fmt):
    rows = [(sid, json.loads(bib)) for sid, bib in con.execute("SELECT short_id, bib FROM docs WHERE bib IS NOT NULL ORDER BY short_id")]
    out = [render(csl, sid, fmt) for sid, csl in rows]
    if fmt == "csl":
        return json.dumps(out, ensure_ascii=False, indent=2)
    plain = lambda s: unicodedata.normalize("NFKD", s.replace("*", "")).encode("ascii", "ignore").decode().casefold()  # Â sorts with A
    return "\n\n".join(sorted(out, key=plain) if fmt == "abnt" else out)  # ABNT lists are alphabetical


def source_cropper(src):
    """Returns (crop(page_no, bbox) -> (mime, bytes) | None, close()). Crops come from the source file."""
    from docvortex.document.pdf import PDFDocument
    from mineru.filetypes import IMAGE_EXTENSIONS

    ext = os.path.splitext(src)[1].lower().lstrip(".")
    with open(src, "rb") as fh:
        data = fh.read()
    doc = PDFDocument(data) if ext == "pdf" else PDFDocument.from_image(data) if ext in IMAGE_EXTENSIONS else None

    def crop(page_no, bbox):
        if doc is None or not bbox:
            return None
        try:
            art = doc.render_image(page_no - 1, bbox=bbox, image_format="jpeg")
        except ValueError as e:  # empty or off-page bbox: skip this figure, keep the rest
            print(f"warning: no crop for page {page_no}: {e}", file=sys.stderr)
            return None
        return art.mime_type, art.data

    return crop, (doc.close if doc is not None else lambda: None)


def blocks_from_middle_json(json_path, src, want_md):
    """Returns (rendered full markdown or None if not wanted, block dicts, page count). Needs mineru/docvortex (the muocr venv)."""
    from docvortex.content.tree import iter_image_payloads
    from docvortex.render.markdown import render_markdown
    from mineru.doclib.core.middle_json import read_cached_middle_json

    mj = read_cached_middle_json(json_path)
    crop, close = source_cropper(src)
    out = []
    for page in mj.pages:
        pno = page.page_idx + 1
        for pos, blk in enumerate(page.blocks, 1):
            def placeholder(_b, pno=pno, pos=pos):
                return f"![figure](page:{pno}/block:{pos})"

            one = mj.model_copy(update={"pages": [page.model_copy(update={"blocks": [blk]})]})
            md = render_markdown(one, image_renderer=placeholder)
            images = []
            for p in iter_image_payloads(blk):
                # MinerU PDFs carry no base64 in middle_json: the figure is cropped from the source by bbox.
                m = re.match(r"data:([^;,]+);base64,(.*)$", p.image_base64 or "", re.S)
                got = (m.group(1), base64.b64decode(m.group(2))) if m else crop(pno, p.bbox)
                if got:
                    images.append(got)
                    if want_md:  # the full .md then embeds the figure as base64, like mineru-kit's own markdown
                        p.image_base64 = f"data:{got[0]};base64,{base64.b64encode(got[1]).decode()}"
            if md.strip() or images:
                out.append({"page": pno, "block": pos, "type": str(getattr(blk.type, "value", blk.type)),
                            "md": md, "images": images})
    close()
    return (render_markdown(mj) if want_md else None), out, len(mj.pages)


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="muocr", description="Query the local muocr index (filled by `muocr -i`).")
    ap.add_argument("--db", required=True, help="index file")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search", help="full-text search over blocks (ignores case and accents)")
    s.add_argument("query", help="words to find; the last one matches as a prefix")
    s.add_argument("-n", type=int, default=10, help="number of hits (default 10)")
    s.add_argument("--doc", help="search one document only (its short id)")
    r = sub.add_parser("read", help="print a page or block as markdown")
    r.add_argument("locator", help="doc:ID/page:N or doc:ID/page:N/block:M")
    r.add_argument("--image", action="store_true", help="save the stored figure/table crop instead (needs -o)")
    r.add_argument("-o", dest="out", help="file for --image")
    st = sub.add_parser("status", help="is this file indexed? prints `indexed doc:ID ...` or `not-indexed` (exit 0)")
    st.add_argument("file", help="the PDF or image to look up (matched by content)")
    st.add_argument("--sha", help="(internal) the file's sha256, when the caller already has it")
    sub.add_parser("list", help="list indexed documents")
    sub.add_parser("check", help="(internal) exit 0 if the index can be opened and written")
    c = sub.add_parser("cite", help="show, fill or export the citation of a document")
    c.add_argument("id", nargs="?", help="short id from `muocr list` (not needed with --all)")
    c.add_argument("--doi", help="fetch the citation for this DOI from doi.org (only the DOI is sent)")
    c.add_argument("--detect", action="store_true", help="list DOIs printed on pages 1-2 (offline)")
    c.add_argument("--set", action="append", metavar="KEY=VALUE",
                   help="set a field by hand (title, author, year, type, publisher, container-title, volume, issue, page, DOI, URL)")
    c.add_argument("--yes", action="store_true", help="save the --doi result without asking")
    c.add_argument("-f", dest="force", action="store_true", help="let --doi replace a hand-entered citation")
    c.add_argument("--csl", action="store_true", help="print CSL-JSON (for pandoc --citeproc or Zotero)")
    c.add_argument("--bibtex", action="store_true", help="print BibTeX")
    c.add_argument("--abnt", action="store_true", help="print the ABNT NBR 6023 reference (**bold** marks the highlighted title)")
    c.add_argument("--all", action="store_true", help="export every document that has a citation (with --csl or --bibtex)")
    mg = sub.add_parser("merge", help="two indexed documents are the same file: keep one, drop the other")
    mg.add_argument("keep", help="short id of the document to keep")
    mg.add_argument("drop", help="short id of the document to remove (its content hash becomes an alias)")
    f = sub.add_parser("forget", help="remove a document from the index")
    f.add_argument("id", help="short id from `muocr list`")
    i = sub.add_parser("ingest", help="(internal) index one parsed file")
    i.add_argument("--src", required=True)
    i.add_argument("--json", required=True)
    i.add_argument("--sha", help="(internal) sha256 of --src, when the caller already has it")
    i.add_argument("--md-out", help="also write the full markdown here")
    a = ap.parse_args(argv)
    if a.cmd == "cite" and sum([a.abnt, a.bibtex, a.csl]) > 1:
        ap.error("choose one of --abnt, --bibtex, --csl")

    con = connect(a.db)
    if a.cmd == "search":
        for loc, typ, name, snip in search(con, a.query, a.n, a.doc):
            print(f"{loc}\t{typ}\t{name}\t{snip}")
    elif a.cmd == "read":
        if a.image and not a.out:
            sys.exit("error: --image needs -o FILE")
        print(read(con, a.locator, a.out if a.image else None))
    elif a.cmd == "status":
        if not os.path.isfile(a.file):
            print(f"error: {a.file}: no such file", file=sys.stderr)
            sys.exit(2)
        print(status(con, a.sha or sha256_of(a.file), os.path.realpath(a.file)))
    elif a.cmd == "check":
        try:
            con.execute("INSERT INTO aliases VALUES('check', 'check')")  # a real write, undone below
            con.rollback()
        except sqlite3.Error as e:
            sys.exit(f"error: the index {a.db} is not writable: {e}")
    elif a.cmd == "list":
        print("\n".join(listing(con)))
    elif a.cmd == "cite":
        if a.all:
            print(cite_all(con, "abnt" if a.abnt else "bibtex" if a.bibtex else "csl"))
        elif a.id:
            print(cite(con, a))
        else:
            sys.exit("error: give a document id, or --all")
    elif a.cmd == "merge":
        merge(con, a.keep, a.drop)
        print(f"merged doc:{a.drop} into doc:{a.keep}")
    elif a.cmd == "forget":
        forget(con, a.id)
    elif a.cmd == "ingest":
        md, blocks, pages = blocks_from_middle_json(a.json, a.src, bool(a.md_out))
        if a.md_out:
            with open(a.md_out, "w", encoding="utf-8") as fh:
                fh.write(md)
        sha = a.sha or sha256_of(a.src)
        sid = store(con, sha, os.path.realpath(a.src), blocks, pages)
        n_img = sum(len(b["images"]) for b in blocks)
        print(f"indexed doc:{sid} ({len(blocks)} blocks, {n_img} images)", file=sys.stderr)
        for score, osid, opages, opath in similar_docs(con, sha):  # possible duplicates: the caller decides
            print(f"similar doc:{osid} score={score:.2f} pages={opages} path={opath}", file=sys.stderr)


if __name__ == "__main__":
    main()
