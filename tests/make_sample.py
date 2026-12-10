"""Build a small typeset-style PDF for testing pdf2epub.py.

It has a title page, running heads, page numbers, large chapter headings,
justified and indented paragraphs, a line-end hyphenation, a paragraph that
runs across a page break, italics and a scene break.

Usage: python3 tests/make_sample.py sample.pdf
"""
import sys

import pymupdf as fz

W, H, LEFT, RIGHT, SIZE = 412, 608, 56, 355, 10.3
doc = fz.open()


def put_line(p, y, text, indent=False, last=False, italic=False):
    """Draw one line, justified to the right margin unless it ends a paragraph."""
    x = LEFT + 16 if indent else LEFT
    font = "tiit" if italic else "tiro"
    words = text.split()
    if last or len(words) < 2:
        p.insert_text((x, y), text, fontname=font, fontsize=SIZE)
        return
    widths = [fz.get_text_length(w, fontname=font, fontsize=SIZE) for w in words]
    gap = (RIGHT - x - sum(widths)) / (len(words) - 1)
    for w, wl in zip(words, widths):
        p.insert_text((x, y), w, fontname=font, fontsize=SIZE)
        x += wl + gap


def page(number, lines, heading=None):
    p = doc.new_page(width=W, height=H)
    if heading:
        w = fz.get_text_length(heading, fontname="tiro", fontsize=22)
        p.insert_text(((W - w) / 2, 140), heading, fontname="tiro", fontsize=22)
        y = 200
    else:
        p.insert_text((180, 38), "A. N. AUTHOR", fontname="tiro", fontsize=7)
        y = 80
    for spec in lines:
        if spec is None:                      # blank line = scene break
            y += 16
            continue
        text, flags = spec   # flags: i = indented, l = last line of paragraph, e = italic
        put_line(p, y, text, indent="i" in flags, last="l" in flags, italic="e" in flags)
        y += 16
    p.insert_text((W / 2 - 4, H - 30), str(number), fontname="tiro", fontsize=9)


title = doc.new_page(width=W, height=H)
title.insert_text((130, 250), "Sample Book", fontname="tiro", fontsize=24)
title.insert_text((160, 290), "A. N. Author", fontname="tiro", fontsize=12)

page(1, [
    ("The first paragraph of the chapter begins here and it runs on for", "i"),
    ("a while, long enough that the typesetter had to hyphen-", ""),
    ("ate a word at the end of a line before it finally ends.", "l"),
    ("A second paragraph follows, also indented, and it carries on", "i"),
    ("across the page break so we can check that it is rejoined", ""),
], heading="Chapter One")
page(2, [
    ("properly with the text on the following page of the book.", "l"),
    None,
    ("After a scene break the text starts flush left, as is usual.", "l"),
    ("Then normal indented paragraphs resume, with some words", "i"),
    ("set in italic type to check that emphasis survives the trip", "e"),
    ("through the converter intact.", "l"),
])
page(3, [("Chapter two opens with a single short paragraph.", "il")], heading="Chapter Two")
doc.save(sys.argv[1])
