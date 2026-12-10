"""Smoke test: build the sample PDF, convert it, and check the EPUB's structure.

Run with:  python3 -m pytest tests   (or just: python3 tests/test_convert.py)
"""
import pathlib
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent


def build(tmp):
    pdf, epub = tmp / "sample.pdf", tmp / "sample.epub"
    subprocess.run([sys.executable, str(ROOT / "tests" / "make_sample.py"), str(pdf)], check=True)
    subprocess.run([sys.executable, str(ROOT / "pdf2epub.py"), str(pdf), str(epub),
                    "--title", "Sample Book", "--author", "A. N. Author", "--isbn", "978-0-00-000000-2"],
                   check=True)
    return zipfile.ZipFile(epub)


def test_sample():
    with tempfile.TemporaryDirectory() as d:
        z = build(pathlib.Path(d))
        names = z.namelist()
        assert names[0] == "mimetype" and z.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
        opf = z.read("OEBPS/content.opf").decode()
        assert "urn:isbn:9780000000002" in opf
        assert '<itemref idref="nav"/>' in opf                      # contents page is in the reading order
        spine = re.findall(r'<itemref idref="([^"]+)"/>', opf)
        manifest = dict(re.findall(r'<item id="([^"]+)" href="([^"]+)"', opf))
        assert [manifest[i] for i in spine[:2]] == ["cover.xhtml", "notice.xhtml"]   # note right after cover
        assert "converted from PDF" in z.read("OEBPS/notice.xhtml").decode()
        nav = z.read("OEBPS/nav.xhtml").decode()
        assert re.findall(r'class="ch"><a href="[^"]+">([^<]+)<', nav) == ["Chapter One", "Chapter Two"]
        ch1 = z.read("OEBPS/ch001.xhtml").decode()
        text = re.sub(r"<[^>]+>", "", ch1)
        assert "hyphenate a word" in text                           # line-end hyphen removed
        assert "is rejoined properly" in text                       # paragraph joined across pages
        assert "A. N. AUTHOR" not in text                           # running head dropped
        assert not re.search(r">\s*\d+\s*<", ch1)                   # page numbers dropped
        assert ch1.count('class="brk"') == 1                        # one scene break
        assert "<em>set in italic type" in ch1                      # italics kept
        assert 'href="nav.xhtml#c1"' in ch1                         # heading links back to contents


if __name__ == "__main__":
    test_sample()
    print("ok")
