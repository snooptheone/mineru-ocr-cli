# Identify documents by file content

The index identifies a document by the sha256 of the input file. It ignores the path and the work the file contains. This way `muocr` recognizes a renamed or moved copy without running OCR again. The accepted cost is that a re-saved copy has other bytes, so `muocr` runs OCR on it again and keeps it as a separate document until a person merges the two.

## Considered Options

- Identify by path. `muocr` would run OCR again on a renamed or moved file.
- Identify by the work, or merge on similar text. A revision looks nearly identical to the original, so `muocr` could merge the two by mistake.
