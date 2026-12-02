"""Citation records for muocr: everything that reads or writes one lives here. Standard library only.

A citation record is a CSL-JSON object kept as text. Callers pass the text around and never parse it.
Errors raise CitationError. Nothing here prints, prompts or exits.
"""
import html
import http.client
import json
import os
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")  # Crossref's pattern, unanchored for scanning text
CSL_ACCEPT = "application/vnd.citationstyles.csl+json"


class CitationError(Exception):
    pass


def _load(record):
    try:
        return json.loads(record)
    except ValueError as e:
        raise CitationError(f"unreadable citation record: {e}")


def _year(csl):
    try:
        return str(csl["issued"]["date-parts"][0][0] or "") or None
    except (KeyError, IndexError, TypeError):
        return None


def _kind(csl):
    """The type of a record. One entered by hand stores none unless `--set type=` gave it."""
    return csl.get("type") or ("article-journal" if csl.get("container-title") else "report")


_PARTICLES = ("de", "da", "do", "dos", "das")


def _name(a):
    """(family, given) of a person with a Portuguese particle moved behind the given name, as the references of the
    guides do it: Crossref's `de Oliveira, Gabriel` -> `Oliveira, Gabriel de` (`SANTOS, Luiz dos`, not `DOS SANTOS`)."""
    family, given = a.get("family", ""), a.get("given", "")
    first, _, rest = family.strip().partition(" ")
    family, rest = family.strip(), rest.strip()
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


def short(record):
    """NBR 10520 call, without the parentheses: `Brasil, 2024` / `Polack; Thomas, 2020` / `Smith et al., 2020`
    (4 or more authors) / `A flor [...], 2021` (no author: first word of the title)."""
    csl = _load(record)
    names = [n for n in _author_names(csl) if n]
    if names:
        who = "; ".join(names) if len(names) <= 3 else f"{names[0]} et al."
    else:
        title, lead = (csl.get("title") or "?"), _lead_words(csl.get("title") or "?")
        who = " ".join(lead) + (" [...]" if len(title.split()) > len(lead) else "")
    return f"{who}, {_year(csl) or '[s. d.]'}"


def _pages(csl, dash):
    """The page range with its dash, however it was typed or OCR'd, written as `dash`."""
    return re.sub(r"\s*[-\u2010-\u2015]+\s*", dash, str(csl.get("page") or ""))


def _plain(csl):
    """One plain-text reference line; enough to paste, not a full style engine (use pandoc --citeproc for that)."""
    def listed(people):
        return "; ".join(a["literal"] if a.get("literal") else ", ".join(_name(a)).strip(", ") for a in people)

    authors, editors = csl.get("author") or [], csl.get("editor") or []
    who = listed(authors) if authors else listed(editors) + " (org.)" if editors else ""
    parts = [who, f"({_year(csl) or 's.d.'})", csl.get("title", ""), csl.get("container-title") or csl.get("publisher", "")]
    vol = csl.get("volume", "")
    if csl.get("issue"):
        vol += f"({csl['issue']})"
    if csl.get("page"):
        vol += f":{_pages(csl, '-')}"
    parts.append(vol)
    for k, label in (("DOI", "doi:"), ("URL", "")):
        if csl.get(k):
            parts.append(label + csl[k])
    return ". ".join(p.strip().rstrip(".") for p in parts if p and p.strip())


def _bibtex(csl, key):
    kind = {"article-journal": "article", "book": "book", "report": "techreport", "chapter": "incollection",
            "thesis": "phdthesis"}.get(_kind(csl), "misc")
    def joined(role):  # names as the source gave them: BibTeX styles handle particles themselves
        return " and ".join(f"{{{a['literal']}}}" if a.get("literal") else f"{a.get('family', '')}, {a.get('given', '')}"
                            for a in csl.get(role) or [])

    fields = {"author": joined("author"), "editor": joined("editor"), "title": csl.get("title"), "year": _year(csl), "volume": csl.get("volume"),
              "number": csl.get("issue") or (csl.get("number") if kind == "techreport" else None),
              "pages": _pages(csl, "--") or None, "eid": csl.get("article-number"), "doi": csl.get("DOI"), "url": csl.get("URL"),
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


def _abnt(csl):
    """ABNT NBR 6023 reference. `**bold**` is the highlighted title, `*italic*` the Latin expressions (*In*, *et al.*, [*S. l.*]).
    Models: journal article, book chapter, conference paper, thesis, legislation; everything else (guides, reports, books,
    web pages, datasets) takes the book layout. Set `publisher-place`, `edition`, `editor`, `genre` and `event-title`
    where they apply."""
    typ, title = _kind(csl), csl.get("title", "")
    authors, editors = csl.get("author") or [], csl.get("editor") or []
    online = bool(csl.get("DOI") or csl.get("URL"))  # [S. l.] is for printed works; online the place may be left out
    who = _people(authors) if authors else _people(editors) + " (org.)" if editors else ""
    by_title = not who
    ed = _people(editors) + " (org.)" if editors else ""
    year = _year(csl) or "[s. d.]"
    pages = f"p. {_pages(csl, '-')}" if csl.get("page") else str(csl.get("article-number", ""))  # e-location replaces the pages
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


def _render(csl, doc_id, style):
    if style == "plain":
        return _plain(csl)
    if style == "abnt":
        return _abnt(csl)
    if style == "bibtex":
        return _bibtex(csl, _key(csl, doc_id))
    if style == "csl":
        return {**csl, "type": _kind(csl), "id": _key(csl, doc_id)}  # csl: the document's key always wins
    raise ValueError(f"unknown style {style!r}")


def _key(csl, sid):
    names = [n for n in _author_names(csl) if n]
    base = re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", names[0] if names else "doc").encode("ascii", "ignore").decode().lower())
    return f"{base or 'doc'}{_year(csl) or ''}_{sid}"  # the doc id keeps keys unique


CSL_KEEP = ("type", "title", "author", "issued", "container-title", "volume", "issue", "page", "DOI", "URL",
            "publisher", "ISSN", "ISBN", "number", "publisher-place", "edition", "editor", "genre", "event-title",
            "event-place")
CSL_TYPES = {"journal-article": "article-journal", "book-chapter": "chapter", "posted-content": "article",
             "proceedings-article": "paper-conference", "dissertation": "thesis", "monograph": "book",
             "reference-book": "book", "report-component": "report", "standard": "standard"}


def _clean(raw):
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


def http_get(url, headers):
    """The network adapter: the body of a GET. Raises OSError (HTTPError included)."""
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=10) as r:
        return r.read()


def _fetch(doi, fetch, notes):
    """CSL-JSON for a DOI from doi.org (Crossref, DataCite, mEDRA). Only the DOI leaves the machine."""
    mail = os.environ.get("MUOCR_MAILTO")
    ua = "muocr/1" + (f" (mailto:{mail})" if mail else "")
    try:
        raw = fetch("https://doi.org/" + urllib.parse.quote(doi, safe="/()"), {"Accept": CSL_ACCEPT, "User-Agent": ua})
        csl = _clean(json.loads(raw.decode("utf-8")))
    except urllib.error.HTTPError as e:
        raise CitationError(f"doi.org answered {e.code} for {doi} ({'DOI not found; check the OCR digits' if e.code == 404 else 'no metadata'})")
    except (OSError, http.client.HTTPException, ValueError) as e:  # URLError is an OSError
        raise CitationError(f"cannot fetch {doi}: {e}")
    if csl.get("type") == "article-journal" and not csl.get("page") and (num := _article_number(doi, ua, fetch, notes)):
        csl["article-number"] = num
    return csl


def _article_number(doi, ua, fetch, notes):
    """Crossref's `article-number` (the e-location: `e07322020`, `18382`) of an article that has no pages. doi.org's CSL
    leaves it out, so ask Crossref's API. Best effort: no number is a normal answer."""
    try:
        raw = fetch("https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="/()"), {"User-Agent": ua})
        return str(json.loads(raw.decode("utf-8")).get("message", {}).get("article-number") or "")
    except (OSError, http.client.HTTPException, ValueError) as e:  # URLError is an OSError
        notes.append(f"no article-number for {doi}: {e}")  # a failed lookup is not "the article has none"
        return ""


def _date_parts(key, v):
    """`2026-10-22` (or `2021-09`, `2021` for `issued`) as CSL date-parts; `accessed` needs the whole day."""
    try:
        p = [int(x) for x in v.split("-")]
        if not 1 <= len(p) <= 3 or not 1000 <= p[0] <= 9999 or (key == "accessed" and len(p) != 3):
            raise ValueError
        datetime(*p, *[1] * (3 - len(p)))  # checks the month and the day
    except (ValueError, TypeError):
        raise CitationError(f"{key} wants YYYY-MM-DD{'' if key == 'accessed' else ' (month and day optional)'}, got {v!r}")
    return p


def _apply(pairs, base=None):
    """Build/update CSL-JSON from `key=value` strings. `author` is `Family, Given; Family2, Given2`, or one name with no comma
    (an institution: stored as a literal). `year` becomes `issued`; `issued` and `accessed` take a date (`2026-10-22`)."""
    csl = dict(base or {})
    for kv in pairs:
        k, sep, v = kv.partition("=")
        if not sep or not k.strip() or not v.strip():
            raise CitationError(f"--set wants key=value, got {kv!r}")
        k, v = k.strip(), v.strip()
        if k == "year":
            if not v.isdigit():
                raise CitationError(f"year must be a number, got {v!r}")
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
    return csl


# ---- interface ----

def _stamp(csl):
    if csl.get("URL") and "accessed" not in csl:  # ABNT wants the day the source was read, not the day of the export
        t = datetime.now()
        csl = {**csl, "accessed": {"date-parts": [[t.year, t.month, t.day]]}}
    return json.dumps(csl, ensure_ascii=False)


def from_doi(doi, fetch=None):
    """(record, notes) for a DOI or a doi.org URL. `fetch(url, headers) -> bytes` defaults to http_get."""
    doi = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:)", "", doi.strip(), flags=re.I)
    notes = []
    return _stamp(_fetch(doi, fetch or http_get, notes)), notes


def with_fields(record, pairs):
    """A new record: `record` (or an empty one when None) with the `key=value` pairs of `--set` applied."""
    return _stamp(_apply(pairs, _load(record) if record else {}))


def find_dois(texts):
    """DOIs printed in the texts, in order, without duplicates."""
    found = []
    for md in texts:
        text = html.unescape(md or "").translate({0x2010: "-", 0x2011: "-", 0x2012: "-", 0x2013: "-", 0x2014: "-"})
        for m in DOI_RE.findall(text):
            doi = m.rstrip(".,;:-_")
            while doi.endswith(")") and doi.count(")") > doi.count("("):
                doi = doi[:-1]
            if doi.lower() not in (d.lower() for d in found):
                found.append(doi)
    return found


def reference(record, style="plain", doc_id=""):
    """The reference of one document: plain, abnt, bibtex or csl. The last two need `doc_id` for the citation key."""
    out = _render(_load(record), doc_id, style)
    return json.dumps(out, ensure_ascii=False, indent=2) if style == "csl" else out


def reference_list(entries, style):
    """The reference list of `(doc_id, record)` pairs: a CSL-JSON array, or the references separated by blank lines."""
    out = [_render(_load(record), doc_id, style) for doc_id, record in entries]
    if style == "csl":
        return json.dumps(out, ensure_ascii=False, indent=2)
    plain = lambda s: unicodedata.normalize("NFKD", s.replace("*", "")).encode("ascii", "ignore").decode().casefold()  # Â sorts with A
    return "\n\n".join(sorted(out, key=plain) if style == "abnt" else out)  # ABNT lists are alphabetical
