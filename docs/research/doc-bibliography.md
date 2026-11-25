# Document bibliography metadata for muocr

Scope: show the PDF name in `muocr search`, and store citation metadata per document, filled by DOI lookup.
Sources are primary (official docs or live API responses). "Tested" means I called the API on 2026-11-25 with DOI `10.1056/NEJMoa2034577` (PMID 33301246). Anything I could not read at the primary source is listed under "Not verified".

## 1. Crossref REST API

- Single work: `GET https://api.crossref.org/works/{doi}` returns `{"message": {...}}`. Tested. Source: https://api.crossref.org/works/10.1056/NEJMoa2034577
- Fields seen in `message` (tested): `title` (array of strings), `author` (array of `{given, family, sequence}`), `container-title` (array), `issued.date-parts` (`[[2020,12,31]]`), `type` (`"journal-article"`), `DOI`, `publisher`, `volume`, `issue`, `page`, `ISSN` (array), `URL`.
- Non-Crossref DOIs (DataCite, mEDRA, etc.) give 404: "will only work for Crossref DOIs". `GET /works/{doi}/agency` tells which agency registered it. Source: https://github.com/CrossRef/rest-api-doc (marked deprecated, but current API still at api.crossref.org).
- `select` trims the response: `/works?sample=10&select=DOI,title`. Sources: same repo; https://www.crossref.org/documentation/retrieve-metadata/rest-api/tips-for-using-the-crossref-rest-api/
- Title search: `GET /works?query.bibliographic=<title and authors>&rows=3`. Field "useful for citation look up. Includes titles, authors, ISSNs and publication years". `query.title` is deprecated in its favour. Source: https://github.com/CrossRef/rest-api-doc
  - The score is relevance, not a match proof. Always show the top hit to the user and require confirmation before saving.
- Polite pool: no signup. Send `?mailto=you@example.org` or a `User-Agent` like `muocr/1 (https://example.org; mailto:you@example.org)`. HTTPS only. Source: https://github.com/CrossRef/rest-api-doc
- Rate limits (current table). Source: https://www.crossref.org/documentation/retrieve-metadata/rest-api/access-and-authentication/

  | Pool | DOI lookup | Filters/queries | Concurrency |
  |---|---|---|---|
  | Public | 5/s | 1/s | 1 |
  | Polite | 10/s | 3/s | 3 |
  | Plus (paid) | 150/s | 150/s | none |

  Advertised limits appear in `X-Rate-Limit-Limit` and `X-Rate-Limit-Interval` response headers. On HTTP 429 back off (Tips page above).
- Content negotiation, a second route to the same data: `curl -LH "Accept: application/vnd.citationstyles.csl+json" https://doi.org/{doi}`. Other types: `application/x-bibtex`, `application/x-research-info-systems` (RIS; Crossref and DataCite, not mEDRA). Codes: 200, 204 (no metadata), 404 (DOI not found), 406 (cannot serve that type). It works across Crossref, DataCite and mEDRA, so it covers DOIs `/works` rejects. `text/x-bibliography` takes `style` and `locale`. Source: https://citation.doi.org/docs.html
  - Consequence: for a single DOI, one `doi.org` request with the CSL-JSON Accept header gives ready CSL JSON from any of those three agencies. No field mapping is needed.

## 2. NCBI E-utilities and PMC ID converter

- Rate limit: 3 requests/s without key, 10/s with `api_key`; also send `tool` and `email`. I only saw this as a fragment of the page text (the NCBI bookshelf page served a bot check), so re-confirm at https://www.ncbi.nlm.nih.gov/books/NBK25497/ . Keep the 3/s ceiling in code; muocr issues 1 request per document, so no key is needed.
- DOI to PMID (tested):
  `GET https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pubmed&term=10.1056/NEJMoa2034577[AID]&retmode=json&tool=muocr`
  returns `esearchresult.count = "1"`, `idlist = ["33301246"]`. `querytranslation` showed `[Publisher ID]`, so `[AID]` is accepted and maps there. Check `count == "1"`; 0 means not indexed (many non-PubMed journals), more than 1 is ambiguous.
- PMID to record (tested):
  `GET https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&id=33301246&retmode=json&tool=muocr`
  `result.<pmid>` has `title`, `authors[] {name:"Polack FP", authtype}`, `source` ("N Engl J Med"), `fulljournalname`, `pubdate` ("2020 Dec 31"), `volume`, `issue`, `pages`, `elocationid` ("doi: ..."), `pubtype[]`, `articleids[] {idtype: pubmed|pmc|doi, value}`.
  - Authors come as "Surname Initials", not given/family. Crossref/CSL is better for citations; use esummary only for PMID/PMCID or when Crossref has no record.
- `efetch` (`db=pubmed&id=PMID&rettype=abstract|xml`) gives the abstract and MeSH. Not needed for citation; not tested here.
- PMC ID Converter (DOI, PMID, PMCID mapping). Source: https://pmc.ncbi.nlm.nih.gov/tools/id-converter-api/
  - Endpoint: `https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/?ids=10.1056/NEJMoa2034577&idtype=doi&format=json&tool=muocr&email=you@example.org`
  - Params: `ids` (comma-separated, one type per request, max 200), `idtype` (`pmcid|pmid|mid|doi`, else autodetected), `format` (`xml` default, `json`, `csv`, `html`), `tool`, `email`, `versions`, `showaiid`.
  - Returns `pmcid`, `pmid`, `doi`. Only articles in PMC are resolved. The page documents a `warnings` array (JSON) and an `ErrorMessage` column (CSV) but not the exact not-found shape. I did not call it.
  - Old URL `www.ncbi.nlm.nih.gov/pmc/tools/id-converter-api/` now 301s to the new host. Do not hard-code the old `idconv/v1.0` path.

## 3. Other lookups (optional; none is needed for the minimum design)

- OpenAlex: `GET https://api.openalex.org/works/doi:10.7717/peerj.4375` or `.../works/https://doi.org/...`. Free without account; an `api_key` query parameter raises the daily budget 10x; `meta.cost_usd` in each response. No rate figures, and no mention of a mailto polite pool, on the overview page. Source: https://help.openalex.org/how-to-use-the-api/api-overview and https://help.openalex.org/how-to-use-the-api/get-single-entities . Useful mostly for non-DOI title matching. Its format is not CSL.
- Unpaywall: `GET https://api.unpaywall.org/v2/{DOI}?email=you@example.org`. Source: https://unpaywall.org/products/api . Gives open-access location only, not citation data. Skip.
- Semantic Scholar: `/graph/v1/paper/DOI:{doi}` is the usual form, but the docs page I could fetch (https://api.semanticscholar.org/api-docs/) rendered as navigation only. Not verified; skip.

## 4. Finding the DOI inside a PDF

- Regex. Crossref's recommendation for modern DOIs: `/^10.\d{4,9}/[-._;()/:A-Z0-9]+$/i`, matching about 74.4M of 74.9M DOIs (~99%). Add `/^10.1002/[^\s]+$/i` for early Wiley DOIs (together ~99.7%). Source: https://www.crossref.org/blog/dois-and-matching-regular-expressions/
  - Caveats from the same page: trailing `.`, `:`, `;`, `-`, `_` get captured when no space follows; typography (line-end periods, en dash for hyphen) corrupts DOIs copied from designed documents. Strip trailing punctuation and normalise en/em dash to `-`, then lowercase for comparison (DOIs are case-insensitive).
  - Unanchored use for scanning text: drop `^`/`$`, use `\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+`. This is my adaptation of the anchored pattern, not a Crossref-published one.
  - Validation: a regex hit proves nothing. Confirm with `GET /works/{doi}` and compare the returned title with the OCR text of page 1 (fuzzy). Reference lists also contain DOIs of other papers, so scan only pages 1-2 and prefer the first hit or one near the words "doi" and "DOI:".
- PDF metadata: XMP keys `prism:doi` and `dc:identifier`, plus the Info dictionary `/Title`, `/Author`, `/Subject`. Read with `pdfinfo -meta file.pdf` or `exiftool -XMP:all file.pdf`. Both are routinely empty or wrong (Word exports put the filename in `/Title`). I did not find an official spec page to cite for the XMP key names and did not test them on the corpus. Treat as hints only.
- Brazilian government guidelines (Ministerio da Saude, CONITEC, PCDT, notas tecnicas) and similar grey literature usually have no DOI. Fallbacks, in order:
  1. Manual entry (`muocr cite ID --title ... --author ... --year ... --publisher ... --url ...`) with CSL type `report` (or `legislation` for portarias).
  2. ISBN printed on the colophon (a CSL `ISBN` field; no lookup required).
  3. Source URL. CSL has `URL` and `accessed`.
  4. Title search with `query.bibliographic` only when a title is already known; coverage of government reports is poor.

## 5. Storage format

- CSL-JSON is what Zotero, pandoc and citeproc consume. pandoc: `--citeproc --bibliography=refs.json`; the input list includes `csljson`, `bibtex`, `biblatex`; default style `chicago-author-date`, `--csl=FILE` to change; also accepts inline `references` metadata. Source: https://pandoc.org/MANUAL.html (I read only the first 100k characters of the page; the file-extension to format mapping is not confirmed there).
- Schema: https://raw.githubusercontent.com/citation-style-language/schema/master/schemas/input/csl-data.json . Relevant keys: `id`, `type`, `title`, `author`, `issued`, `container-title`, `volume`, `issue`, `page`, `DOI`, `PMID`, `PMCID`, `ISBN`, `URL`, `publisher`, `genre`, `number`, `abstract`, `accessed`. Types include `article-journal`, `report`, `book`, `chapter`, `legislation`, `regulation`, `webpage`, `thesis`, `standard`. No `report-number` key; use `number`.
- Note: Crossref's native message uses `title` as an array and `issued` etc.; the `doi.org` CSL-JSON response is already CSL-shaped (title as string). Prefer the doi.org route so the stored blob is CSL-clean. Verify on first implementation with one real call; I did not fetch the CSL response body here.
- Why one JSON column rather than eight columns: the fields differ per type (report vs article), CSL is the lingua franca, and exporting then needs no mapping. Keep a few derived columns only if you need to filter or sort on them (year, doi).
- Exports: BibTeX and RIS come straight from `doi.org` content negotiation (see section 1), or from `pandoc -f csljson -t bibtex` (pandoc lists `csljson` as an input format and BibTeX as a bibliography format; the output side is not confirmed on the page I read). For documents without a DOI, generate BibTeX locally from the CSL JSON.

## 6. Privacy

- Every request above carries only a DOI or PMID. The one exception is the optional `query.bibliographic` title search (title and authors strings, typed by the user or taken from page-1 OCR). Never send page text beyond that string.
- `mailto`/`email`/`tool` identify the operator, not the patient or document. Store the address in config, not code. Crossref and NCBI ask for it so they can contact you; both work without it at the public rate.
- All lookups are explicit user commands. Never auto-query during OCR/indexing.
- The medical/scientific PDFs may be unpublished or patient-related. Do not look up documents whose first page contains clinical data; a DOI regex hit on page 1-2 is fine, a free-text title query needs the user to confirm the string.

## 7. Failure modes (checklist)

- Crossref 404: not a Crossref DOI. Retry once via `https://doi.org/{doi}` with the CSL Accept header (DataCite/mEDRA); if still 404, the DOI is wrong, usually an OCR error.
- doi.org 204 or 406: no metadata, or type not served. Fall back to manual entry.
- Crossref 429 or timeouts: back off, and keep the document without bib (the lookup is best-effort).
- esearch `count` 0: not in PubMed. Many non-biomedical or Brazilian-journal DOIs are not. Not an error.
- PMC converter: only PMC articles resolve; do not treat empty as failure.
- OCR damage in the DOI (`l`/`1`, `O`/`0`, split lines, en dash): validate against the API response before storing.
- Several DOIs on page 1 (version of record plus a supplement or cited paper): show candidates, let the user pick.
- Merged duplicates: this repo has an `aliases` table (sha256 to doc). Key bib to `docs.sha256` of the canonical doc, not to an alias.

## 8. Recommended minimal design

Schema (the codebase already migrates with `ALTER TABLE docs ADD COLUMN`, see `connect()` in `muocr_index.py`):

```sql
ALTER TABLE docs ADD COLUMN bib TEXT;       -- CSL-JSON, NULL = not filled
ALTER TABLE docs ADD COLUMN bib_src TEXT;   -- 'doi:crossref' | 'doi:datacite' | 'manual' | 'pdfmeta'
```

One nullable column avoids a new table and a join; the doc already is the unit. If per-document history or multiple versions are wanted later, move to a `bib(sha256 PK, csl TEXT, src TEXT, fetched_at TEXT)` table instead. Do not add it now.

CLI:
- `muocr search`: print `doc:ID/page:N/block:M  type  <name>  snippet`, where `<name>` is `basename(docs.path)` (always available, offline; the `docs.path` column already exists). Optionally show `bib.title` (truncated) when present. Cost is one join on `docs.sha256`, which `search` already needs.
- `muocr list`: columns `id  pages  name  [year]  path`.
- `muocr cite ID` prints the formatted reference (author, year, title, journal, DOI) from `bib`, or a note that none is stored. `--bibtex`, `--ris`, `--csl` select the export format; `muocr cite --all --csl > refs.json` feeds pandoc.
- `muocr cite ID --doi 10.x/y`: fetch CSL JSON from `https://doi.org/{doi}` with `Accept: application/vnd.citationstyles.csl+json`, `User-Agent: muocr/<ver> (mailto:<configured>)`, 10 s timeout; show the title and ask for confirmation unless `--yes`; store with `bib_src='doi:...'`.
- `muocr cite ID --detect`: scan pages 1-2 of the stored `blocks` for the DOI regex (no network), print candidates, and with `--doi` pick one. Offline and without OCR rerun.
- `muocr cite ID --set title="..." --set year=2024 --set type=report --set publisher="Ministerio da Saude" --set URL=...`: manual entry for no-DOI documents. Manual entries are never overwritten by a later `--doi` without `-f`.
- `muocr cite ID --pmid` (optional, later): add `PMID`/`PMCID` via esearch `[AID]` and the PMC converter, no new dependency beyond `urllib`.

Principles: offline first (search/list never touch the network), manual override wins, a lookup never runs implicitly, only DOI strings leave the machine, standard-library `urllib` plus `json` only.

## Not verified at the primary source

- NCBI 3 req/s and 10 req/s with key: only a text fragment of NBK25497 was readable (bot-check page). Re-confirm before relying on it.
- PMC ID Converter not-found response shape and rate limits (page documents neither).
- Semantic Scholar endpoints and limits; OpenAlex rate figures; Unpaywall limits and fields (pages were empty or navigation-only).
- Contents of the `doi.org` CSL-JSON response body (shape inferred from the CSL schema, not fetched).
- XMP `prism:doi` / `dc:identifier` behaviour on the real corpus.
- pandoc bibliography file-extension mapping.
