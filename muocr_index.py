"""Local index for muocr: MinerU middle_json -> SQLite.

One FTS5 row per block (page/block locators), figures stored as BLOBs outside the FTS table.
Block numbers are positions in the page (1-based), not MinerU's `index`, which may be missing.
Only `ingest` needs mineru/docvortex; the other commands use the standard library.
"""
import argparse
import base64
import hashlib
import html
import os
import re
import sqlite3
import struct
import sys
import unicodedata
from datetime import datetime, timezone

import muocr_cite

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
    return [f"{s}\tpages={p}\tblocks={b}\timages={i}\taliases={al}\tcite={muocr_cite.short(bib) if bib else ''}\t{path}"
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
        # the survivor inherits a record it lacks, and a manual one wins over its pure DOI lookup
        con.execute("UPDATE docs SET bib=(SELECT bib FROM docs WHERE sha256=?), bib_src=(SELECT bib_src FROM docs WHERE sha256=?) "
                    "WHERE sha256=? AND (bib IS NULL OR (bib_src='doi' AND (SELECT bib_src FROM docs WHERE sha256=?)='manual'))",
                    (gone, gone, keep, gone))
        drop(con, gone)
        con.execute("UPDATE aliases SET doc=? WHERE doc=?", (keep, gone))  # earlier aliases follow the survivor
        con.execute("INSERT OR REPLACE INTO aliases VALUES(?,?)", (gone, keep))


def forget(con, sid):
    doc = con.execute("SELECT sha256 FROM docs WHERE short_id=?", (sid,)).fetchone()
    if not doc:
        sys.exit(f"error: no indexed document {sid}")
    with con:
        purge(con, doc[0])


# ---- citations: docs.bib holds the citation record of a document, read and written only by muocr_cite ----

def doc_label(path, bib):
    """File name for search output, plus the short citation when the document has one."""
    name = os.path.basename(path or "") or "?"
    return f"{name} ({muocr_cite.short(bib)})" if bib else name


def detect_dois(con, sid, pages=2):
    """DOIs printed on the first pages of an indexed document. Offline."""
    row = con.execute("SELECT sha256 FROM docs WHERE short_id=?", (sid,)).fetchone()
    if not row:
        sys.exit(f"error: no indexed document {sid}")
    rows = con.execute("SELECT md FROM blocks WHERE sha256=? AND page<=? ORDER BY page, block", (row[0], pages))
    return muocr_cite.find_dois(md for (md,) in rows)


def save_record(con, sid, *, doi=None, fields=(), force=False, confirm, fetch=None):
    """Save the citation record of a document and return it; None when `confirm` refuses.

    With `doi` the record is looked up, `fields` (`key=value`) are applied on top and `confirm(record, notes)` decides.
    Without it `fields` update the stored record. A record with any hand-set field is manual: only `force` lets a
    later lookup replace it. `fetch` goes to muocr_cite.from_doi. Raises CitationError, also when the stored record
    changed or was removed during the lookup or the question; nothing is saved then.
    """
    row = con.execute("SELECT bib, bib_src FROM docs WHERE short_id=?", (sid,)).fetchone()
    if not row:
        raise muocr_cite.CitationError(f"no indexed document {sid}")
    record, src = stored = row
    if doi:
        if record and src == "manual" and not force:
            raise muocr_cite.CitationError("this citation record has hand-set fields; -f to replace it with the DOI lookup")
        muocr_cite.with_fields(None, fields)  # a bad field fails before the network
        found, notes = muocr_cite.from_doi(doi, fetch)
        record = muocr_cite.with_fields(found, fields)
        if not confirm(record, notes):
            return None
    else:
        record = muocr_cite.with_fields(record, fields)
    src = "manual" if fields or not doi else "doi"
    with con:
        n = con.execute("UPDATE docs SET bib=?, bib_src=? WHERE short_id=? AND bib IS ? AND bib_src IS ?",
                        (record, src, sid, *stored)).rowcount
    if not n:  # another process wrote or forgot it during the lookup or the question
        raise muocr_cite.CitationError(f"doc:{sid} changed or was removed meanwhile; nothing saved, run it again")
    return record


def ask_to_save(sid, record, notes, yes):
    """The terminal side of save_record: show what was found and ask, unless `yes`."""
    for note in notes:
        print(f"note: {note}", file=sys.stderr)
    print(f"found: {muocr_cite.reference(record)}", file=sys.stderr)
    if yes:
        return True
    if not sys.stdin.isatty():
        sys.exit("error: not a terminal; check the line above and rerun with --yes")
    print("save for doc:%s? [y/N] " % sid, end="", file=sys.stderr, flush=True)  # `> ref.txt` must not hide it
    try:
        reply = input()
    except EOFError:  # Ctrl-D is a no
        return False
    return reply.strip().lower() in ("y", "s", "yes", "sim")


def cite(con, a):
    if a.detect:
        dois = detect_dois(con, a.id)
        return "\n".join(dois) if dois else "no DOI on pages 1-2 (use --set for a document without one)"
    if a.doi or a.set:
        bib = save_record(con, a.id, doi=a.doi, fields=a.set or [], force=a.force,
                            confirm=lambda record, notes: ask_to_save(a.id, record, notes, a.yes))
        if bib is None:
            sys.exit("not saved")
    else:
        row = con.execute("SELECT bib FROM docs WHERE short_id=?", (a.id,)).fetchone()
        if not row:
            sys.exit(f"error: no indexed document {a.id}")
        bib = row[0]
    if not bib:
        return f"no citation stored for doc:{a.id}; try `muocr cite {a.id} --detect`, then `--doi DOI`, or `--set title=... --set year=...`"
    fmt = "abnt" if a.abnt else "bibtex" if a.bibtex else "csl" if a.csl else None
    if fmt:
        return muocr_cite.reference(bib, fmt, a.id)
    return f"{muocr_cite.short(bib)}\n{muocr_cite.reference(bib)}"


def cite_all(con, style):
    rows = con.execute("SELECT short_id, bib FROM docs WHERE bib IS NOT NULL ORDER BY short_id")
    return muocr_cite.reference_list(rows, style)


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
    try:
        run(argv)
    except muocr_cite.CitationError as e:
        sys.exit(f"error: {e}")


def run(argv):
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
    c.add_argument("-f", dest="force", action="store_true", help="let --doi replace a citation record with hand-set fields")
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
