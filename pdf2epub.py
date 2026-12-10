#!/usr/bin/env python3
"""Convert a text-based PDF (novel, manuscript, typeset book) into a reflowable EPUB 3.

Rebuilds paragraphs from line geometry, drops running heads and page numbers,
keeps italics/bold, detects chapters, and writes a navigable Contents page,
an EPUB 3 nav document and an EPUB 2 NCX for older readers.

Usage: python3 pdf2epub.py book.pdf book.epub --title "..." --author "..." [options]
Run with --help for all options.
"""
import argparse
import collections
import datetime
import html
import mimetypes
import re
import statistics
import sys
import uuid
import zipfile

import pymupdf as fz


# ---------------------------------------------------------------- PDF reading

class Line:
    __slots__ = ("page", "x0", "y0", "x1", "y1", "size", "text", "html", "bold")

    def __init__(self, page, bbox, size, text, markup, bold):
        self.page = page
        self.x0, self.y0, self.x1, self.y1 = bbox
        self.size, self.text, self.html, self.bold = size, text, markup, bold

    @property
    def blank(self):
        return not self.text.strip()


def span_style(span):
    font = span["font"]
    italic = bool(span["flags"] & 2) or "Italic" in font or "Oblique" in font
    bold = bool(span["flags"] & 16) or "Bold" in font or "Semibold" in font or "Black" in font
    return italic, bold


def line_markup(spans, body_size):
    """Return the line as escaped HTML with <em>/<strong>/<sup> runs."""
    out, run, style = [], "", None

    def close():
        if not run:
            return
        it, bd = style
        t = run
        if it:
            t = f"<em>{t}</em>"
        if bd:
            t = f"<strong>{t}</strong>"
        out.append(t)

    for s in spans:
        text = html.escape(s["text"])
        st = span_style(s)
        if not s["text"].strip() and style is not None:
            st = style                      # whitespace inherits the current style
        if s["size"] < body_size * 0.8 and s["text"].strip().isalnum() and len(s["text"].strip()) <= 3:
            text = f"<sup>{text}</sup>"      # e.g. 16th, footnote markers
        if st != style:
            close()
            run, style = "", st
        run += text
    close()
    return "".join(out)


def merge_baseline(page_lines):
    """Join fragments sitting on the same baseline (PDFs often place words or runs separately)."""
    page_lines.sort(key=lambda l: (round(l["bbox"][3]), l["bbox"][0]))
    merged = []
    for l in page_lines:
        m = merged[-1] if merged else None
        same_baseline = m and abs(m["bbox"][3] - l["bbox"][3]) < 2
        blank = lambda x: not "".join(s["text"] for s in x["spans"]).strip()
        if same_baseline and blank(l):
            continue                        # stray whitespace fragment: ignore
        if same_baseline and blank(m):
            merged[-1] = {"bbox": tuple(l["bbox"]), "spans": list(l["spans"])}   # don't let it move x0
            continue
        if same_baseline and l["bbox"][0] >= m["bbox"][2] - 1:
            gap = l["bbox"][0] - m["bbox"][2]
            size = max(s["size"] for s in l["spans"])
            if gap > size * 0.15 and not m["spans"][-1]["text"].endswith(" ") \
                    and not l["spans"][0]["text"].startswith(" "):
                m["spans"].append(dict(m["spans"][-1], text=" "))
            m["spans"].extend(l["spans"])
            m["bbox"] = (m["bbox"][0], min(m["bbox"][1], l["bbox"][1]), l["bbox"][2], max(m["bbox"][3], l["bbox"][3]))
        else:
            merged.append({"bbox": tuple(l["bbox"]), "spans": list(l["spans"])})
    return merged


def read_lines(doc):
    sizes = collections.Counter()
    raw = []
    for pno, page in enumerate(doc):
        page_lines = [l for block in page.get_text("dict")["blocks"] for l in block.get("lines", []) if l["spans"]]
        for l in merge_baseline(page_lines):
            spans = l["spans"]
            for s in spans:
                if s["text"].strip():
                    sizes[round(s["size"], 1)] += len(s["text"])
            raw.append((pno, l, spans))
    body = sizes.most_common(1)[0][0] if sizes else 12.0
    lines = []
    for pno, l, spans in raw:
        text = "".join(s["text"] for s in spans)
        real = [s for s in spans if s["text"].strip()] or spans
        size = max(s["size"] for s in real)
        bold = all(span_style(s)[1] for s in real)
        lines.append(Line(pno, l["bbox"], size, text, line_markup(spans, body), bold))
    return lines, body


def drop_furniture(lines, doc, opts, body_size):
    """Remove page numbers, running heads/feet and watermark-like repeated lines."""
    npages = len(doc)
    h = doc[0].rect.height
    top, bottom = h * opts.margin_top, h * (1 - opts.margin_bottom)
    rep = collections.Counter()
    for l in lines:
        if not l.blank and (l.y1 < top or l.y0 > bottom):
            rep[re.sub(r"\d+", "#", l.text.strip().lower())] += 1
    keep = []
    for l in lines:
        t = l.text.strip()
        edge = l.y1 < top or l.y0 > bottom
        if not t:
            if not edge:                    # blank lines in header/footer zones carry no meaning
                keep.append(l)
            continue
        if edge and (re.fullmatch(r"[\divxlcdmIVXLCDM\-–— ]+", t)
                     or l.size < body_size * 0.85            # small running head/foot
                     or rep[re.sub(r"\d+", "#", t.lower())] >= max(3, npages * 0.1)):
            continue
        keep.append(l)
    return keep


# ------------------------------------------------------------ layout analysis

def layout_metrics(lines):
    body = [l for l in lines if not l.blank]
    x0s = collections.Counter(round(l.x0) for l in body)
    margin = x0s.most_common(1)[0][0]
    indents = [x for x, c in x0s.most_common(10) if margin + 4 <= x <= margin + 60]
    indent = indents[0] if indents else None
    right = statistics.quantiles([l.x1 for l in body], n=20)[17]   # ~90th percentile
    gaps = collections.Counter()
    prev = None
    for l in body:
        if prev and prev.page == l.page and 0 < l.y0 - prev.y0 < 60:
            gaps[round(l.y0 - prev.y0)] += 1
        prev = l
    leading = gaps.most_common(1)[0][0] if gaps else 14
    return margin, indent, right, leading


def ended_early(prev, nxt, right):
    """True if `prev` stopped short although the next line's first word would have fitted on it."""
    if re.search(r"[A-Za-z]-\s*$", prev.text):
        return False                        # hyphenated line break: the word continues
    word = (nxt.text.strip().split() or [""])[0]
    room = right - prev.x1
    return room > (len(word) + 1) * nxt.size * 0.5 + nxt.size


def is_centred(l, margin, right, indent=None):
    """Short line roughly centred in the text block (and not just an indented first line)."""
    left_gap, right_gap = l.x0 - margin, right - l.x1
    min_gap = max(20, (indent - margin) + 15 if indent else 20)
    return (left_gap > min_gap and right_gap > min_gap and abs(left_gap - right_gap) < 18
            and (l.x1 - l.x0) < (right - margin) * 0.8)


# ------------------------------------------------------------------ structure

def detect_chapters(lines, doc, body_size, opts, margin, right):
    """Return a set of indices of lines that start chapters, and their titles."""
    starts = {}
    toc = [] if opts.ignore_bookmarks else [t for t in doc.get_toc() if t[0] <= opts.bookmark_level]
    rx = re.compile(opts.chapter_regex) if opts.chapter_regex else None
    if toc and not rx:
        for _, title, page in toc:
            pno = page - 1
            idx = next((i for i, l in enumerate(lines) if l.page == pno and not l.blank), None)
            if idx is not None:
                starts[idx] = title.strip()
        return starts
    i = 0
    while i < len(lines):
        l = lines[i]
        t = l.text.strip()
        if not t or l.page < opts.skip_front:
            i += 1
            continue
        if rx:
            hit = rx.search(t) and (is_centred(l, margin, right) or len(t) < 60)
        else:
            hit = l.size >= body_size * opts.heading_scale and len(t) < 80
        if hit:
            # merge consecutive heading lines on the same page (e.g. "PART 1" / "JUNIPER")
            parts, j = [t], i + 1
            while j < len(lines) and lines[j].page == l.page:
                n = lines[j]
                nt = n.text.strip()
                if not nt:
                    j += 1
                    continue
                more = (rx.search(nt) if rx else n.size >= body_size * opts.heading_scale) and len(nt) < 80
                if not more:
                    break
                parts.append(nt)
                j += 1
            starts[i] = " ".join(parts)
            for k in range(i + 1, j):
                lines[k].text = ""          # consumed into the heading
            i = j
            continue
        i += 1
    return starts


def join_text(a, b, dehyphenate):
    a = a.rstrip()
    b = b.lstrip()
    if re.search(r"[A-Za-z]-$", a) and not a.endswith(" -"):
        if dehyphenate and b[:1].islower():
            return a[:-1] + b
        return a + b
    return a + " " + b


def build_blocks(lines, margin, indent, right, leading, dehyphenate):
    """Group lines into ('p', html, scene_break) and ('c', [lines], scene_break) blocks."""
    blocks = []
    para = None
    centred = None
    gap_pending = False
    prev = None
    width = right - margin

    def flush():
        nonlocal para, centred
        if para:
            blocks.append(("p", para[0], para[1]))
        if centred:
            blocks.append(("c", centred[0], centred[1]))
        para = centred = None

    for l in lines:
        if l.blank:
            if para or centred:
                gap_pending = True
            flush()
            prev = None
            continue
        markup = l.html.strip()
        big_gap = prev is not None and prev.page == l.page and (l.y0 - prev.y0) > leading * 1.6
        if big_gap:
            gap_pending = True
        unindented = indent is None or l.x0 < margin + (indent - margin) / 2
        if is_centred(l, margin, right, indent) and (prev is None or prev.x1 < right - width * 0.1 or centred):
            if para:
                blocks.append(("p", para[0], para[1]))
                para = None
            if centred is None or big_gap:
                if centred:
                    blocks.append(("c", centred[0], centred[1]))
                centred = [[], gap_pending]
                gap_pending = False
            centred[0].append(markup)
            prev = l
            continue
        if centred:
            blocks.append(("c", centred[0], centred[1]))
            centred = None
        short_prev = prev is not None and ended_early(prev, l, right)
        new_para = para is None or not unindented or short_prev or big_gap
        if new_para:
            if para:
                blocks.append(("p", para[0], para[1]))
            para = [markup, gap_pending and unindented]
            gap_pending = False
        else:
            para[0] = join_text(para[0], markup, dehyphenate)
        prev = l
    flush()
    return blocks


def tidy(s):
    s = re.sub(r"</em>(\s*)<em>", r"\1", s)
    s = re.sub(r"</strong>(\s*)<strong>", r"\1", s)
    return re.sub(r"\s{2,}", " ", s).strip()


# ----------------------------------------------------------------- EPUB output

CSS = """body{margin:0 5%;font-family:serif;line-height:1.45}
p{margin:0;text-indent:1.5em;text-align:justify;hyphens:auto;-webkit-hyphens:auto}
p.first,p.brk{text-indent:0}
p.brk,.centred.brk{margin-top:1.4em}
h1{font-weight:normal;font-style:italic;text-align:center;font-size:1.5em;margin:3em 0 2em}
h1 a{color:inherit;text-decoration:none}
.centred{text-align:center;margin:1em 0}
.front{margin-top:20%;text-align:center}
.front p{text-indent:0;text-align:center;margin:.6em 0}
ol.toc{list-style:none;padding:0;margin:0}
ol.toc li{margin:.55em 0;text-align:left;padding-left:1.5em;text-indent:-1.5em}
ol.toc li.fm{font-style:italic}
ol.toc a{color:inherit;text-decoration:none}
.notice{margin-top:40%;text-align:center;font-style:italic}
.notice p{text-indent:0;text-align:center}
img.cover{display:block;max-width:100%;max-height:100%;margin:0 auto}"""


def xhtml(title, body, lang):
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{lang}" lang="{lang}">
<head><meta charset="utf-8"/><title>{html.escape(title)}</title><link rel="stylesheet" type="text/css" href="style.css"/></head>
<body>
{body}
</body></html>"""


def text_cover(title, author):
    d = fz.open()
    p = d.new_page(width=400, height=600)
    p.draw_rect(p.rect, color=None, fill=(0.13, 0.22, 0.27))
    p.draw_rect(fz.Rect(30, 30, 370, 570), color=(0.85, 0.78, 0.62), width=1.2)

    def centre(y, txt, size, font, col=(0.95, 0.93, 0.88)):
        while fz.get_text_length(txt, fontname=font, fontsize=size) > 320 and size > 10:
            size -= 1
        w = fz.get_text_length(txt, fontname=font, fontsize=size)
        p.insert_text(((400 - w) / 2, y), txt, fontname=font, fontsize=size, color=col)

    centre(240, title, 36, "tiro")
    centre(500, author.upper(), 18, "tiro")
    return p.get_pixmap(dpi=288).tobytes("png"), "image/png", "png"


def front_page_html(lines, margin, right):
    """Front-matter page: keep line breaks, centre everything, group by vertical gaps."""
    groups, cur, prev = [], [], None
    for l in lines:
        if l.blank or not l.text.strip():
            if cur:
                groups.append(cur)
                cur = []
            prev = None
            continue
        # a line that stops well short of the right edge ends its paragraph
        # ...as does a line ending a sentence followed by one starting with a capital (e.g. a source credit)
        ends = re.search(r"[.!?][’'”\"]?\s*$", prev.text) if prev is not None else None
        if prev is not None and cur and (ended_early(prev, l, right)
                                         or (ends and l.text.strip()[:1].isupper())):
            groups.append(cur)
            cur = []
        cur.append(l.html.strip())
        prev = l
    if cur:
        groups.append(cur)
    return "<div class=\"front\">" + "".join(
        f"<p>{tidy(' '.join(g))}</p>" for g in groups) + "</div>"


def write_epub(out, meta, front, chapters, cover, lang, toc_after, notice=None):
    files = []      # (filename, title, xhtml, in_toc, cls)
    files.append(("cover.xhtml", "Cover",
                  xhtml("Cover", f'<div style="text-align:center"><img class="cover" src="cover.{cover[2]}" alt="Cover"/></div>', lang),
                  False, "fm"))
    if notice:
        files.append(("notice.xhtml", "Conversion Note",
                      xhtml("Conversion Note", f'<div class="notice"><p>{html.escape(notice)}</p></div>', lang),
                      False, "fm"))
    for n, (title, body) in enumerate(front, 1):
        files.append((f"front{n:02d}.xhtml", title, xhtml(title, body, lang), n == 1, "fm"))
    for n, (title, blocks) in enumerate(chapters, 1):
        parts = [f'<section epub:type="chapter" id="ch{n}"><h1><a href="nav.xhtml#c{n}">{html.escape(title)}</a></h1>']
        first = True
        for kind, content, brk in blocks:
            if kind == "p":
                cls = ' class="first"' if first else (' class="brk"' if brk else "")
                parts.append(f"<p{cls}>{tidy(content)}</p>")
            else:
                parts.append(f'<div class="centred{" brk" if brk else ""}">' + "<br/>".join(tidy(c) for c in content) + "</div>")
            first = False
        parts.append("</section>")
        files.append((f"ch{n:03d}.xhtml", title, xhtml(title, "\n".join(parts), lang), True, "ch"))

    isbn = meta.get("isbn")
    uid = f"urn:isbn:{isbn}" if isbn else "urn:uuid:" + str(uuid.uuid5(uuid.NAMESPACE_URL, meta["title"] + "|" + meta["author"]))
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # Contents page goes after the cover and the first `toc_after` front-matter pages
    insert_at = (2 if notice else 1) + min(toc_after, len(front))
    spine = []
    for i, f in enumerate(files):
        if i == insert_at:
            spine.append('<itemref idref="nav"/>')
        spine.append(f'<itemref idref="i{i}"/>')
    if insert_at >= len(files):
        spine.append('<itemref idref="nav"/>')

    manifest = "\n".join(f'<item id="i{i}" href="{f[0]}" media-type="application/xhtml+xml"/>' for i, f in enumerate(files))
    first_ch = next((f[0] for f in files if f[4] == "ch"), files[-1][0])
    creator = html.escape(meta["author"])
    surname = meta["author"].split()[-1] if meta["author"].split() else meta["author"]
    file_as = html.escape(f"{surname}, {' '.join(meta['author'].split()[:-1])}".strip(", "))
    opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" xml:lang="{lang}">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="bookid">{uid}</dc:identifier>
<dc:title>{html.escape(meta["title"])}</dc:title>
<dc:creator id="au">{creator}</dc:creator>
<meta refines="#au" property="file-as">{file_as}</meta>
<meta refines="#au" property="role" scheme="marc:relators">aut</meta>
<dc:language>{lang}</dc:language>
{f'<dc:publisher>{html.escape(meta["publisher"])}</dc:publisher>' if meta.get("publisher") else ''}
<meta property="dcterms:modified">{now}</meta>
<meta name="cover" content="cover-img"/>
</metadata>
<manifest>
<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
<item id="css" href="style.css" media-type="text/css"/>
<item id="cover-img" href="cover.{cover[2]}" media-type="{cover[1]}" properties="cover-image"/>
{manifest}
</manifest>
<spine toc="ncx">
{chr(10).join(spine)}
</spine>
<guide><reference type="cover" title="Cover" href="cover.xhtml"/><reference type="toc" title="Contents" href="nav.xhtml"/><reference type="text" title="Start" href="{first_ch}"/></guide>
</package>"""

    toc_files = [f for f in files if f[3]]
    li = []
    for f in toc_files:
        anchor = f' id="c{int(f[0][2:5])}"' if f[4] == "ch" else ""
        li.append(f'<li{anchor} class="{f[4]}"><a href="{f[0]}">{html.escape(f[1])}</a></li>')
    nav = xhtml("Contents", f"""<nav epub:type="toc" id="toc"><h1>Contents</h1><ol class="toc">
{chr(10).join(li)}
</ol></nav>
<nav epub:type="landmarks" hidden=""><ol><li><a epub:type="cover" href="cover.xhtml">Cover</a></li><li><a epub:type="toc" href="nav.xhtml">Contents</a></li><li><a epub:type="bodymatter" href="{first_ch}">Start of Content</a></li></ol></nav>""", lang)

    ncx_items = toc_files[:1] + [("nav.xhtml", "Contents")] + toc_files[1:]
    navpts = "\n".join(
        f'<navPoint id="n{i}" playOrder="{i + 1}"><navLabel><text>{html.escape(f[1])}</text></navLabel><content src="{f[0]}"/></navPoint>'
        for i, f in enumerate(ncx_items))
    ncx = f"""<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><head><meta name="dtb:uid" content="{uid}"/><meta name="dtb:depth" content="1"/><meta name="dtb:totalPageCount" content="0"/><meta name="dtb:maxPageNumber" content="0"/></head>
<docTitle><text>{html.escape(meta["title"])}</text></docTitle><navMap>
{navpts}
</navMap></ncx>"""

    container = ('<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                 '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", container, compress_type=zipfile.ZIP_DEFLATED)
        for name, data in [("content.opf", opf), ("nav.xhtml", nav), ("toc.ncx", ncx), ("style.css", CSS)] + [(f[0], f[2]) for f in files]:
            z.writestr("OEBPS/" + name, data, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr(f"OEBPS/cover.{cover[2]}", cover[0], compress_type=zipfile.ZIP_STORED)
    return len(chapters)


# ------------------------------------------------------------------------ main

def load_cover(path, meta):
    if not path:
        return text_cover(meta["title"], meta["author"])
    mime = mimetypes.guess_type(path)[0] or ""
    if mime in ("image/jpeg", "image/png"):
        with open(path, "rb") as fh:
            return fh.read(), mime, "jpg" if mime == "image/jpeg" else "png"
    pix = fz.Pixmap(path)                   # convert other formats (e.g. GIF, BMP) to PNG
    return pix.tobytes("png"), "image/png", "png"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf")
    ap.add_argument("epub")
    ap.add_argument("--title", help="book title (default: PDF metadata or file name)")
    ap.add_argument("--author", help="author name (default: PDF metadata)")
    ap.add_argument("--isbn", help="ISBN, used as the book's unique identifier")
    ap.add_argument("--publisher")
    ap.add_argument("--lang", default="en", help="BCP 47 language tag, e.g. en-GB (default: en)")
    ap.add_argument("--cover", help="cover image (JPEG/PNG; others are converted). Default: generated text cover")
    ap.add_argument("--chapter-regex",
                    help="regex matching chapter heading lines, e.g. '^Chapter \\d+' or '^\\S+ / [a-z-]+$'. "
                         "Default: PDF bookmarks if present, else lines noticeably larger than body text")
    ap.add_argument("--heading-scale", type=float, default=1.35,
                    help="a line this many times the body font size counts as a heading (default 1.35)")
    ap.add_argument("--bookmark-level", type=int, default=1, help="deepest bookmark level used as chapters (default 1)")
    ap.add_argument("--ignore-bookmarks", action="store_true")
    ap.add_argument("--skip-pages", default="", help="pages to drop entirely, 1-based, e.g. '1-2,5'")
    ap.add_argument("--skip-front", type=int, default=1,
                    help="never look for chapters in the first N pages (default 1: the title page)")
    ap.add_argument("--toc-after", type=int, default=99,
                    help="put the Contents page after this many front-matter pages (default: after all of them)")
    ap.add_argument("--front-title", action="append", default=[],
                    help="title for each front-matter page, in order (repeatable). Default: 'Title Page', 'Front Matter 2'…")
    ap.add_argument("--dehyphenate", choices=["auto", "yes", "no"], default="auto",
                    help="remove line-end hyphens from typeset (hyphenated) text. auto = decide from the PDF")
    ap.add_argument("--notice", default="This EPUB was converted from PDF. Formatting may be inconsistent.",
                    help="text of the conversion note shown on the page after the cover")
    ap.add_argument("--no-notice", action="store_true", help="leave out the conversion note page")
    ap.add_argument("--margin-top", type=float, default=0.07, help="fraction of page height treated as header zone")
    ap.add_argument("--margin-bottom", type=float, default=0.07, help="fraction of page height treated as footer zone")
    opts = ap.parse_args(argv)

    doc = fz.open(opts.pdf)
    md = doc.metadata or {}
    meta = {
        "title": opts.title or md.get("title") or re.sub(r"[_-]+", " ", opts.pdf.rsplit("/", 1)[-1].rsplit(".", 1)[0]).strip(),
        "author": opts.author or md.get("author") or "Unknown",
        "isbn": re.sub(r"[^0-9Xx]", "", opts.isbn) if opts.isbn else None,
        "publisher": opts.publisher,
    }

    skip = set()
    for part in filter(None, opts.skip_pages.split(",")):
        a, _, b = part.partition("-")
        skip.update(range(int(a) - 1, int(b or a)))

    lines, body_size = read_lines(doc)
    lines = [l for l in lines if l.page not in skip]
    lines = drop_furniture(lines, doc, opts, body_size)
    if not any(not l.blank for l in lines):
        sys.exit("No text found. Is this a scanned PDF? Run OCR first (e.g. ocrmypdf).")
    margin, indent, right, leading = layout_metrics(lines)

    if opts.dehyphenate == "auto":
        text_lines = [l for l in lines if not l.blank]
        hy = sum(bool(re.search(r"[a-z]-$", l.text.rstrip())) for l in text_lines)
        dehyph = hy / max(1, len(text_lines)) > 0.02
    else:
        dehyph = opts.dehyphenate == "yes"

    starts = detect_chapters(lines, doc, body_size, opts, margin, right)
    if not starts:
        print("warning: no chapters detected; the whole book becomes one section. "
              "Try --chapter-regex or --heading-scale.", file=sys.stderr)
        first = next(i for i, l in enumerate(lines) if not l.blank)
        starts = {first: meta["title"]}

    order = sorted(starts)
    # front matter: everything before the first chapter, one XHTML file per PDF page
    front = []
    pre = lines[:order[0]]
    for n, pno in enumerate(sorted({l.page for l in pre if not l.blank})):
        title = opts.front_title[n] if n < len(opts.front_title) else ("Title Page" if n == 0 else f"Front Matter {n + 1}")
        front.append((title, front_page_html([l for l in pre if l.page == pno], margin, right)))

    chapters = []
    for k, s in enumerate(order):
        end = order[k + 1] if k + 1 < len(order) else len(lines)
        body = lines[s + 1:end]
        chapters.append((starts[s], build_blocks(body, margin, indent, right, leading, dehyph)))

    n = write_epub(opts.epub, meta, front, chapters, load_cover(opts.cover, meta), opts.lang, opts.toc_after,
                  None if opts.no_notice else opts.notice)
    print(f"wrote {opts.epub}: {len(front)} front-matter pages, {n} chapters, "
          f"{sum(len(c[1]) for c in chapters)} blocks (dehyphenate={'on' if dehyph else 'off'})")


if __name__ == "__main__":
    main()
