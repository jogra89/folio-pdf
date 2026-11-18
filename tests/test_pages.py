import os

import pymupdf as fitz
import pytest

from folio.core import pages as P
from folio.core.merge import merge_files
from folio.core.split import plan_split, split_document


def make(n: int, prefix: str = "p", toc: bool = True, blanks: tuple = ()) -> fitz.Document:
    d = fitz.open()
    for i in range(n):
        page = d.new_page()
        if i not in blanks:
            page.insert_text((72, 72), f"{prefix}{i + 1}", fontsize=24)
    if toc:
        d.set_toc([[1, f"Chapter {i // 2 + 1}", i + 1] for i in range(0, n, 2)])
    return d


def labels(d: fitz.Document) -> list[str]:
    return [d[i].get_text().strip() for i in range(d.page_count)]


def save(d: fitz.Document, path) -> str:
    d.save(str(path))
    return str(path)


def test_rotate_delete_move():
    d = make(6)
    P.rotate_pages(d, [0, 2], 90)
    assert [d[i].rotation for i in range(3)] == [90, 0, 90]
    P.delete_pages(d, [1, 2])
    assert labels(d) == ["p1", "p4", "p5", "p6"]
    assert all(e[2] >= 1 for e in d.get_toc())  # no dead bookmarks left
    with pytest.raises(ValueError):
        P.delete_pages(d, list(range(d.page_count)))
    new = P.move_pages(d, [3], 0)
    assert new == [0] and labels(d) == ["p6", "p1", "p4", "p5"]
    new = P.move_pages(d, [0, 1], 4)
    assert new == [2, 3] and labels(d) == ["p4", "p5", "p6", "p1"]


def test_duplicate_reverse_blank():
    d = make(3)
    assert P.duplicate_pages(d, [0, 2]) == [1, 4]
    assert labels(d) == ["p1", "p1", "p2", "p3", "p3"]
    d = make(4)
    P.reverse_pages(d)
    assert labels(d) == ["p4", "p3", "p2", "p1"]
    P.reverse_pages(d, [1, 2])
    assert labels(d) == ["p4", "p2", "p3", "p1"]
    new = P.insert_blank(d, 2, 2)
    assert new == [2, 3] and d.page_count == 6 and labels(d)[2] == ""


def test_insert_replace_extract(tmp_path):
    d = make(4)
    other = save(make(3, prefix="x", toc=False), tmp_path / "other.pdf")
    assert P.insert_file(d, other, 1, "3,1") == [1, 2]
    assert labels(d)[:4] == ["p1", "x3", "x1", "p2"]
    P.replace_pages(d, 0, other, "2")
    assert labels(d)[0] == "x2" and d.page_count == 6
    out = tmp_path / "ex.pdf"
    written = P.extract_pages(d, [3, 4], str(out))
    assert labels(fitz.open(written[0])) == ["p2", "p3"]
    files = P.extract_pages(d, [0, 5], str(tmp_path / "sep.pdf"), separate=True)
    assert len(files) == 2 and all(os.path.exists(f) for f in files)


def test_insert_image_file(tmp_path):
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 300, 200), 0)
    pix.clear_with(180)
    img = tmp_path / "pic.png"
    pix.save(str(img))
    d = make(1)
    P.insert_file(d, str(img), 1)
    assert d.page_count == 2 and d[1].get_images()


def test_merge(tmp_path):
    a = save(make(4, "a"), tmp_path / "a.pdf")
    b = save(make(3, "b"), tmp_path / "b.pdf")
    out = tmp_path / "m.pdf"
    res = merge_files([{"path": a, "pages": "2-3"}, {"path": b}], str(out), bookmarks="both")
    m = fitz.open(out)
    assert res["pages"] == 5 and labels(m) == ["a2", "a3", "b1", "b2", "b3"]
    toc = m.get_toc()
    assert toc[0][:3] == [1, "a", 1] and any(t[0] == 2 for t in toc)
    m.close()
    res = merge_files([{"path": a}, {"path": b}], str(out), bookmarks="none", start_odd=True)
    m = fitz.open(out)
    # a has 4 pages -> b already starts on page 5 (odd): no padding needed
    assert m.page_count == 7 and not m.get_toc()
    m.close()
    merge_files([{"path": b}, {"path": a}], str(out), start_odd=True)
    m = fitz.open(out)
    assert m.page_count == 3 + 1 + 4  # one blank page after b's 3 pages
    m.close()
    merge_files([{"path": a}, {"path": b}], str(tmp_path / "blank.pdf"), blank_between=True)
    assert fitz.open(tmp_path / "blank.pdf").page_count == 8


def test_split_plans(tmp_path):
    d = make(10)
    assert [len(p) for _, p in plan_split(d, "every", every=4)] == [4, 4, 2]
    assert [p for _, p in plan_split(d, "ranges", ranges="1-3; 4-5\n9-")] == [[0, 1, 2], [3, 4], [8, 9]]
    parts = plan_split(d, "bookmarks", level=1)
    assert len(parts) == 5 and parts[0][0] == "Chapter 1" and parts[0][1] == [0, 1]
    assert [len(p) for _, p in plan_split(d, "oddeven")] == [5, 5]
    assert len(plan_split(d, "single")) == 10
    db = make(7, blanks=(2, 5), toc=False)
    assert [p for _, p in plan_split(db, "blank")] == [[0, 1], [3, 4], [6]]


def test_split_document_and_size(tmp_path):
    src = save(make(10), tmp_path / "src.pdf")
    res = split_document(src, str(tmp_path / "out"), "every", every=3)
    assert len(res["files"]) == 4
    assert all(os.path.exists(f["path"]) for f in res["files"])
    assert os.path.basename(res["files"][0]["path"]) == "src_part1.pdf"
    res = split_document(src, str(tmp_path / "bm"), "bookmarks", level=1)
    assert os.path.basename(res["files"][0]["path"]) == "src - Chapter 1.pdf"
    # size split: every part must respect the limit
    big = fitz.open()
    for i in range(6):
        page = big.new_page()
        noise = os.urandom(200 * 200 * 3)  # incompressible, ~120 KB per page
        pix = fitz.Pixmap(fitz.csRGB, 200, 200, noise, 0)
        page.insert_image(page.rect, pixmap=pix)
        page.insert_text((72, 72), f"img{i}")
    bp = str(tmp_path / "big.pdf")
    big.save(bp, garbage=3, deflate=True)
    limit_mb = (os.path.getsize(bp) / 1024 / 1024) / 2.5
    res = split_document(bp, str(tmp_path / "sz"), "size", max_mb=limit_mb)
    assert len(res["files"]) >= 2
    for f in res["files"]:
        assert os.path.getsize(f["path"]) <= limit_mb * 1024 * 1024 or f["pages"] == 1
