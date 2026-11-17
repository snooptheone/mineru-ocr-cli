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
import sys
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs(
  sha256 TEXT PRIMARY KEY, short_id TEXT UNIQUE NOT NULL, path TEXT, parsed_at TEXT);
CREATE TABLE IF NOT EXISTS blocks(
  sha256 TEXT NOT NULL, page INT NOT NULL, block INT NOT NULL, type TEXT, md TEXT,
  PRIMARY KEY(sha256, page, block));
CREATE VIRTUAL TABLE IF NOT EXISTS blocks_fts USING fts5(
  text, sha256 UNINDEXED, page UNINDEXED, block UNINDEXED, tokenize='unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS images(
  sha256 TEXT NOT NULL, page INT NOT NULL, block INT NOT NULL, mime TEXT, data BLOB,
  PRIMARY KEY(sha256, page, block));
"""
LOCATOR = re.compile(r"^doc:([0-9a-f]+)/page:([1-9]\d*)(?:/block:([1-9]\d*))?$")


def connect(db):
    os.makedirs(os.path.dirname(os.path.abspath(db)), exist_ok=True)
    con = sqlite3.connect(db)
    try:
        con.executescript(SCHEMA)
    except sqlite3.OperationalError as e:
        sys.exit(f"error: cannot create the index ({e}); this Python's SQLite needs FTS5")
    return con


TABLE_TAG = re.compile(r"</?(?:table|thead|tbody|tfoot|tr|td|th|caption|colgroup|col|br)\b[^>]*>", re.I)


def plain_text(md):
    """Text for the FTS column: no table tags, no figure placeholders. A lone `<` or `>` in prose stays."""
    md = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", md)
    return " ".join(html.unescape(TABLE_TAG.sub(" ", md)).split())


def drop(con, sha, page=None):
    """Delete one page of a document, or the whole document (docs row included) when page is None."""
    cond, args = ("sha256=?", (sha,)) if page is None else ("sha256=? AND page=?", (sha, page))
    for t in ("blocks", "blocks_fts", "images") + (("docs",) if page is None else ()):
        con.execute(f"DELETE FROM {t} WHERE {cond}", args)


def store(con, sha, path, blocks, pages=None):
    """blocks: dicts {page, block, type, md, images: [(mime, bytes)]}. Replaces `pages` (default: the
    pages the blocks cover; pass the parsed pages so a page that now has no blocks is emptied too).

    A document with the same path but another sha256 is an older version of the file: it is dropped.
    """
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with con:
        for (old,) in con.execute("SELECT sha256 FROM docs WHERE path=? AND sha256!=?", (path, sha)).fetchall():
            drop(con, old)
        row = con.execute("SELECT short_id FROM docs WHERE sha256=?", (sha,)).fetchone()
        if row:
            sid = row[0]
        else:
            n = 7
            while con.execute("SELECT 1 FROM docs WHERE short_id=?", (sha[:n],)).fetchone():
                n += 1
            sid = sha[:n]
        con.execute("INSERT INTO docs VALUES(?,?,?,?) ON CONFLICT(sha256) DO UPDATE SET "
                    "path=excluded.path, parsed_at=excluded.parsed_at", (sha, sid, path, now))
        for page in set(pages if pages is not None else (b["page"] for b in blocks)):
            drop(con, sha, page)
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
    sql = ("SELECT d.short_id, f.page, f.block, b.type, snippet(blocks_fts, 0, '[', ']', '...', 14) "
           "FROM blocks_fts f JOIN docs d ON d.sha256=f.sha256 "
           "JOIN blocks b ON b.sha256=f.sha256 AND b.page=f.page AND b.block=f.block "
           "WHERE blocks_fts MATCH ?" + (" AND d.short_id=?" if doc else "") + " ORDER BY rank LIMIT ?")
    args = (match, doc, limit) if doc else (match, limit)
    return [(f"doc:{s}/page:{p}/block:{b}", t, " ".join(sn.split())) for s, p, b, t, sn in con.execute(sql, args)]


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
    q = ("SELECT d.short_id, (SELECT COUNT(DISTINCT page) FROM blocks b WHERE b.sha256=d.sha256), "
         "(SELECT COUNT(*) FROM blocks b WHERE b.sha256=d.sha256), "
         "(SELECT COUNT(*) FROM images i WHERE i.sha256=d.sha256), d.path FROM docs d ORDER BY d.parsed_at DESC")
    return [f"{s}\tpages={p}\tblocks={b}\timages={i}\t{path}" for s, p, b, i, path in con.execute(q)]


def forget(con, sid):
    doc = con.execute("SELECT sha256 FROM docs WHERE short_id=?", (sid,)).fetchone()
    if not doc:
        sys.exit(f"error: no indexed document {sid}")
    with con:
        drop(con, doc[0])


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


def blocks_from_middle_json(json_path, src):
    """Returns (rendered full markdown, block dicts, parsed page numbers). Needs mineru/docvortex (the muocr venv)."""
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
                    # The full .md then embeds the figure as base64, like mineru-kit's own markdown.
                    p.image_base64 = f"data:{got[0]};base64,{base64.b64encode(got[1]).decode()}"
            if md.strip() or images:
                out.append({"page": pno, "block": pos, "type": str(getattr(blk.type, "value", blk.type)),
                            "md": md, "images": images})
    close()
    return render_markdown(mj), out, [pg.page_idx + 1 for pg in mj.pages]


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
    sub.add_parser("list", help="list indexed documents")
    f = sub.add_parser("forget", help="remove a document from the index")
    f.add_argument("id", help="short id from `muocr list`")
    i = sub.add_parser("ingest", help="(internal) index one parsed file")
    i.add_argument("--src", required=True)
    i.add_argument("--json", required=True)
    i.add_argument("--md-out", required=True)
    a = ap.parse_args(argv)

    con = connect(a.db)
    if a.cmd == "search":
        for loc, typ, snip in search(con, a.query, a.n, a.doc):
            print(f"{loc}\t{typ}\t{snip}")
    elif a.cmd == "read":
        if a.image and not a.out:
            sys.exit("error: --image needs -o FILE")
        print(read(con, a.locator, a.out if a.image else None))
    elif a.cmd == "list":
        print("\n".join(listing(con)))
    elif a.cmd == "forget":
        forget(con, a.id)
    elif a.cmd == "ingest":
        md, blocks, pages = blocks_from_middle_json(a.json, a.src)
        with open(a.md_out, "w", encoding="utf-8") as fh:
            fh.write(md)
        sid = store(con, sha256_of(a.src), os.path.realpath(a.src), blocks, pages)
        n_img = sum(len(b["images"]) for b in blocks)
        print(f"indexed doc:{sid} ({len(blocks)} blocks, {n_img} images)", file=sys.stderr)


if __name__ == "__main__":
    main()
