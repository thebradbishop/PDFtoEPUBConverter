# pdf2epub

Turns a text-based PDF (a novel, a manuscript exported from Word, a typeset book) into a
reflowable EPUB 3 that validates with EPUBCheck.

What it does:

- **Rebuilds paragraphs from the page layout.** It joins lines and pages back into
  paragraphs, detects indents and scene breaks, removes line-end hyphenation in typeset text,
  and keeps italics, bold and small superscripts (e.g. *16th*).
- **Drops page furniture.** Page numbers and running headers and footers are removed.
- **Detects chapters.** It uses the PDF's bookmarks if there are any. Otherwise it looks for
  headings set larger than the body text, or lines matching a pattern you give it.
- **Builds a navigable table of contents.** You get a Contents page in the reading order
  (each entry links to its chapter, and each chapter heading links back), an EPUB 3 nav
  document for the reader's chapter menu, and an NCX for older readers.
- **Keeps front matter.** Pages before the first chapter (title page, epigraphs…) are kept
  as centred pages.
- **Adds a conversion note.** A page right after the cover says "This EPUB was converted
  from PDF. Formatting may be inconsistent." Change it with `--notice "…"` or leave it out
  with `--no-notice`.
- **Adds metadata and a cover.** You can set the title, author, ISBN, publisher and
  language, and supply a cover image. Without one, it generates a plain text cover.

## Install

```bash
pip install -r requirements.txt
```

Requires Python 3.9+ and [PyMuPDF](https://pymupdf.readthedocs.io/).

## Usage

```bash
python3 pdf2epub.py book.pdf book.epub --title "Book Title" --author "Author Name"
```

Common options:

| Option | What it does |
| --- | --- |
| `--isbn 978…` | Sets the ISBN, used as the book's unique identifier |
| `--cover cover.jpg` | Uses this image as the cover (JPEG/PNG; other formats are converted) |
| `--lang en-GB` | Sets the book's language (default `en`) |
| `--chapter-regex '…'` | Matches chapter heading lines, for when headings are body-sized |
| `--heading-scale 1.35` | How much larger than body text a line must be to count as a heading |
| `--front-title "Title Page" --front-title Epigraph` | Names front-matter pages (repeatable) |
| `--toc-after N` | Places the Contents page after N front-matter pages (default: after all of them) |
| `--notice "…"` / `--no-notice` | Changes or removes the conversion note after the cover |
| `--skip-pages 1-2,5` | Drops pages entirely, numbered from 1 |
| `--skip-front N` | Never looks for chapters in the first N pages (default 1) |
| `--dehyphenate auto\|yes\|no` | Removes line-end hyphens (`auto` decides from the PDF) |
| `--ignore-bookmarks` | Ignores PDF bookmarks when detecting chapters |

Run `python3 pdf2epub.py --help` for the full list.

### Example: a manuscript with body-sized chapter headings

These chapter headings look like `aon / one` and are the same size as the text, so a
pattern picks them out:

```bash
python3 pdf2epub.py manuscript.pdf book.epub \
  --title "My Novel" --author "Jane Doe" --lang en-GB --cover cover.jpg \
  --chapter-regex '^\S+(?:[ ‘-]\S+)* / [a-z-]+$' \
  --front-title "Title Page" --front-title Epigraph
```

### Checking the result

[EPUBCheck](https://www.w3.org/publishing/epubcheck/) is the standard validator:

```bash
pip install epubcheck
```

```bash
epubcheck book.epub
```

## Tests

```bash
python3 tests/test_convert.py
```

The test builds a small typeset-style PDF (`tests/make_sample.py`), converts it, and checks
that:

- the chapters and Contents page are right
- line-end hyphens are removed
- a paragraph running across a page break is rejoined
- the running head and page numbers are dropped
- the scene break is detected
- italics are kept

## Limitations

- **Scanned PDFs** have no text layer. Run OCR first (e.g. `ocrmypdf`).
- **Images, tables, footnotes and multi-column layouts** aren't reconstructed. The tool is
  built for prose.
- **Dehyphenation can't always tell** a soft line-break hyphen from a real one at the end of
  a line (`twenty-` / `two`). Use `--dehyphenate no` for text that wasn't auto-hyphenated.
- **Broken font encodings** (e.g. "Te" instead of "The" where a ligature glyph has no
  Unicode mapping) are copied as they are.
- **Use it on PDFs you have the right to convert.** Don't use it to strip watermarks from
  advance copies or to repackage pirated books.
