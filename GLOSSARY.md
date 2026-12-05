# muocr

A local index of OCR'd documents that can be searched and cited.

## Language

### Indexing

**Index**:
The local store of documents that can be searched and read. As a verb, to read a whole file and store it there as a **Document**.
_Avoid_: database, scan, parse, ingest

**OCR**:
To extract the text of a scanned page or image.
_Avoid_: scan, parse

**Document**:
The content of one file as held in the **Index**. A renamed copy is the same document and a re-saved copy with other content is another; the path is only where that content was last seen.
_Avoid_: file, work

**Document ID**:
The short identifier of a **Document**.
_Avoid_: short ID, hash

**Block**:
One piece of content at a given position on a page of a **Document**.

**Locator**:
The address of a page or **Block** of a **Document**, such as `doc:ab12cd3/page:4/block:7`. It is not interchangeable with a MinerU locator.
_Avoid_: address

**Figure**:
A **Block** that is a picture in the source.

**Crop**:
The stored cut-out of the source page for one **Block**, whether a **Figure**, a table or an equation.
_Avoid_: image

**Stale document**:
A **Document** whose last known path now holds other content.
_Avoid_: old version

**Re-index**:
To replace a stored **Document** by indexing the same content again. The document keeps its **Citation record**.
_Avoid_: redo

**Forget**:
To remove a **Document** from the **Index**, along with its **Aliases**.
_Avoid_: delete

### Duplicates

**Similar document**:
A **Document** whose text is nearly the same as another's. The **Index** only flags it. A person decides whether it is a **Re-saved copy** or a **Revision**.
_Avoid_: duplicate

**Re-saved copy**:
A **Document** with the same text as another but different file content. The two stay separate until a person **Merges** them.
_Avoid_: duplicate, same file

**Revision**:
A **Document** holding a changed text of the same work. It stays separate and is never merged.
_Avoid_: duplicate, new version

**Merge**:
To declare two **Documents** the same, keeping one and turning the other into an **Alias**.
_Avoid_: dedup

**Alias**:
The content of a merged-away **Document**, which now resolves to the kept one.
_Avoid_: duplicate

### Citations

**Citation record**:
The bibliographic data kept for one **Document**.
_Avoid_: bib, citation

**Reference**:
The full list entry that describes a **Document**, written from its **Citation record** in a given style.
_Avoid_: citation, reference line

**Reference list**:
The **References** of several **Documents** written together in one style.
_Avoid_: bibliography, export

**Short citation**:
The author-and-year call used inside running text, such as `Brasil, 2024`.
_Avoid_: short cite, label
