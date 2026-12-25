"""OCR tests (need Tesseract or Windows OCR; skipped otherwise)."""
import os
import unicodedata

import pymupdf as fitz
import pytest

from folio.core.ocr.engines import available_engines
from folio.core.ocr.pipeline import assemble, ocr_document, ocr_page
from folio.core.ocr.scripts import fix_word
from tests.ocr_samples import TEXT_EL, TEXT_EN, cer, image_pdf, make_source_page, render_gray

ENGINES = [e.id for e in available_engines()]
pytestmark = pytest.mark.skipif(not ENGINES, reason="no OCR engine available")
ENGINE = "folio" if "folio" in ENGINES else "tesseract" if "tesseract" in ENGINES else ENGINES[0] if ENGINES else "auto"


def test_script_fix():
    assert fix_word("µήνα", "Greek") == "μήνα"
    assert fix_word("H", "Greek") == "Η"
    assert fix_word("H", "Latin") == "H"
    assert fix_word("Hello", "Greek") == "Hello"          # clearly Latin word stays Latin
    assert fix_word("5µm", "Latin") == "5µm"              # micro sign kept in Latin context
    assert fix_word("ΑΘHΝΑ", None) == "ΑΘΗΝΑ"


@pytest.fixture(scope="module")
def scans(tmp_path_factory):
    d = tmp_path_factory.mktemp("ocr")
    src = fitz.open()
    make_source_page(src, TEXT_EN)
    make_source_page(src, TEXT_EL)  # (adding a page invalidates older Page objects: index again)
    path = image_pdf([render_gray(src[0]), render_gray(src[1])], str(d / "scan.pdf"))
    return d, src, path


def _iou(a: fitz.Rect, b: fitz.Rect) -> float:
    inter = (a & b).get_area()
    return inter / max(1e-6, a.get_area() + b.get_area() - inter)


def test_ocr_text_and_positions(scans):
    d, src, path = scans
    out = str(d / "out.pdf")
    res = ocr_document(path, out, {"engine": ENGINE, "langs": ["ell", "eng"]}, workers=2)
    assert res["pages"] == 2 and res["words"] > 100
    doc = fitz.open(out)
    assert cer(TEXT_EN, doc[0].get_text()) < 0.02
    assert cer(TEXT_EL, doc[1].get_text()) < 0.02
    # invisible words sit exactly on top of the scanned words
    for word in ("Invoice", "issued", "thirty", "accounts"):
        want = src[0].search_for(word)[0]
        got = doc[0].search_for(word)
        assert got, word
        assert _iou(want, got[0]) > 0.6, (word, want, got[0])
    assert doc[1].search_for("μίσθωμα")  # Greek searchable with proper μ


def test_rotated_and_cropped_pages(scans, tmp_path):
    d, src, _path = scans
    # Page stored rotated: image drawn sideways in PDF space, /Rotate 90 displays it upright
    img = render_gray(src[0])
    import numpy as np
    sideways = np.ascontiguousarray(np.rot90(img, 1))  # 90° counter-clockwise
    doc = fitz.open()
    page = doc.new_page(width=842, height=595)
    h, w = sideways.shape
    page.insert_image(page.rect, pixmap=fitz.Pixmap(fitz.csGRAY, w, h, sideways.tobytes(), 0))
    page.set_rotation(90)
    page2 = doc.new_page(width=700, height=950)
    page2.insert_image(fitz.Rect(50, 60, 645, 902), pixmap=fitz.Pixmap(fitz.csGRAY, img.shape[1], img.shape[0], img.tobytes(), 0))
    page2.set_cropbox(fitz.Rect(50, 60, 645, 902))
    path = str(tmp_path / "rot.pdf")
    doc.save(path)
    out = str(tmp_path / "rot_ocr.pdf")
    ocr_document(path, out, {"engine": ENGINE, "langs": ["eng"], "autorotate": False}, workers=1)
    res = fitz.open(out)
    for pno in (0, 1):
        assert cer(TEXT_EN, res[pno].get_text()) < 0.03, pno
        want = src[0].search_for("Invoice")[0]
        got = res[pno].search_for("Invoice")[0] * res[pno].rotation_matrix  # displayed coordinates
        assert _iou(want, got) > 0.6, (pno, want, got)


def test_skip_and_redo(scans, tmp_path):
    d, src, path = scans
    out1 = str(tmp_path / "a.pdf")
    ocr_document(path, out1, {"engine": ENGINE, "langs": ["eng"]}, pages=[0], workers=1)
    r = ocr_page(out1, 0, {"engine": ENGINE, "langs": ["eng"], "mode": "skip"})
    assert r["status"] == "skipped" and r["kind"] == "ocr"
    r = ocr_page(out1, 0, {"engine": ENGINE, "langs": ["eng"], "mode": "redo"})
    assert r["status"] == "ok"
    out2 = str(tmp_path / "b.pdf")
    assemble(out1, out2, [r])
    text = fitz.open(out2)[0].get_text()
    assert text.count("Invoice") == 1  # old layer replaced, not duplicated
    # pages with real text are skipped
    born_digital = str(tmp_path / "digital.pdf")
    src.save(born_digital)
    assert ocr_page(born_digital, 0, {"engine": ENGINE})["status"] == "skipped"


@pytest.mark.skipif("folio" not in ENGINES, reason="Folio AI models not installed")
@pytest.mark.parametrize("turn", [0, 90, 180, 270])
def test_folio_ai_orientation(turn):
    import cv2
    import numpy as np
    from folio.core.ocr import neural
    doc = fitz.open()
    make_source_page(doc, TEXT_EL)
    img = np.rot90(render_gray(doc[0]), turn // 90)      # counter-clockwise turn
    got = neural.orientation(cv2.cvtColor(np.ascontiguousarray(img), cv2.COLOR_GRAY2BGR), ["ell", "eng"])
    assert got is not None and got[0] == turn and (turn == 0 or got[1] >= 2.0)


@pytest.mark.skipif("folio" not in ENGINES, reason="Folio AI models not installed")
def test_folio_ai_mixed_alphabets():
    """Greek and Latin letters that look alike must end up in the right alphabet (search depends on it)."""
    import cv2
    from folio.core.ocr import neural
    doc = fitz.open()
    make_source_page(doc, "Windows 11 Pro και Microsoft Office. ΤΟ ΚΕΙΜΕΝΟ ΜΕ ΤΟΝΟΥΣ των πελατών, Adobe Acrobat.")
    lines = neural.read_lines(cv2.cvtColor(render_gray(doc[0]), cv2.COLOR_GRAY2BGR), ["ell", "eng"])
    text = " ".join(t for ln in lines for t, _c, _q in ln)
    for word in ("Windows", "Pro", "και", "Microsoft", "ΤΟ", "ΚΕΙΜΕΝΟ", "ΜΕ", "των", "πελατών,", "Adobe", "Acrobat."):
        assert word in text.split(), (word, text)


def test_greek_latin_lookalikes():
    from folio.core.ocr import neural as n
    assert n.purify("TO", True) == "ΤΟ" and n.purify("Wίηdows", True) == "Windows"
    assert n.purify("A4", True) == "A4" and n.purify("κaι", False) == "και"


@pytest.mark.skipif("folio" not in ENGINES, reason="Folio AI models not installed")
def test_folio_ai_polytonic_text_layer(tmp_path):
    """Ancient / polytonic Greek: breathings and accents are read and can be searched in the finished PDF."""
    words = "Ἐν ἀρχῇ ἦν ὁ Λόγος, καὶ ὁ Λόγος ἦν πρὸς τὸν Θεόν, καὶ Θεὸς ἦν ὁ Λόγος. Τῇ αὐτῇ ἡμέρᾳ ἡ Ἑλλὰς ἑορτάζει."
    font = r"C:\Windows\Fonts\times.ttf"
    if not os.path.exists(font):
        pytest.skip("no polytonic font")
    src = fitz.open()
    src.new_page().insert_textbox(fitz.Rect(70, 80, 525, 400), words, fontsize=14, lineheight=1.5,
                                  fontname="F0", fontfile=font)
    path = image_pdf([render_gray(src[0])], str(tmp_path / "poly.pdf"))
    out = str(tmp_path / "poly_ocr.pdf")
    ocr_document(path, out, {"engine": "folio", "langs": ["ell", "eng"]}, workers=1)
    res = fitz.open(out)
    assert cer(unicodedata.normalize("NFC", words), res[0].get_text()) < 0.03, res[0].get_text()
    assert res[0].search_for("ἀρχῇ")


@pytest.mark.skipif("folio" not in ENGINES, reason="Folio AI models not installed")
def test_folio_ai_codes_and_addresses():
    """Signs only the second reader knows (@ # _) and codes made of look-alike letters."""
    import cv2
    from folio.core.ocr import neural
    doc = fitz.open()
    make_source_page(doc, "Στείλτε email στο info@example.gr ή maria_k@example.com. Χαρτί A4, κωδικός B-2040 #15.")
    lines = neural.read_lines(cv2.cvtColor(render_gray(doc[0]), cv2.COLOR_GRAY2BGR), ["ell", "eng"])
    got = " ".join(t for ln in lines for t, _c, _q in ln).split()
    for word in ("info@example.gr", "maria_k@example.com.", "A4,", "B-2040", "#15.", "κωδικός"):
        assert word in got, (word, got)


@pytest.mark.skipif("folio" not in ENGINES, reason="Folio AI models not installed")
def test_folio_ai_word_boxes_cover_the_words():
    """Selecting and highlighting: every word box must lie on its printed word."""
    import cv2
    from folio.core.ocr import neural
    doc = fitz.open()
    page = make_source_page(doc, TEXT_EL) or doc[0]
    img = render_gray(page)
    k = img.shape[1] / page.rect.width
    truth = [(w[4], [v * k for v in w[:4]]) for w in page.get_text("words")]
    got = [(t, [q[:, 0].min(), q[:, 1].min(), q[:, 0].max(), q[:, 1].max()])
           for ln in neural.read_lines(cv2.cvtColor(img, cv2.COLOR_GRAY2BGR), ["ell", "eng"]) for t, _c, q in ln]
    good = sum(any(t == w and abs(b[0] - tb[0]) < 0.12 * (tb[3] - tb[1]) + 2 and abs(b[2] - tb[2]) < 0.12 * (tb[3] - tb[1]) + 2
                   for t, b in got) for w, tb in truth)
    assert good >= 0.9 * len(truth), (good, len(truth))


def test_ocr_worker_plan():
    """Several pages at once only when memory allows it (each page worker needs over 1 GB)."""
    from folio.util import plan_ocr
    assert plan_ocr(100, free_gb=3, cores=4) == (1, 4)
    assert plan_ocr(100, free_gb=0.5, cores=16)[0] == 1
    assert plan_ocr(1, free_gb=60, cores=16) == (1, 8)
    w, t = plan_ocr(100, free_gb=60, cores=16)
    assert 4 <= w <= 8 and w * t <= 16
    assert plan_ocr(2, free_gb=60, cores=16) == (2, 8)       # a short document: more threads per page
    w, t = plan_ocr(100, free_gb=7, cores=16)
    assert w * 1.4 <= 6 and w * t <= 16


def test_replace_file_on_another_drive(tmp_path, monkeypatch):
    """Batch OCR writes to the temp folder; the PDF may be on another drive, where Windows cannot rename."""
    import errno
    from folio.core import pages
    real = os.replace

    def replace(a, b):
        if os.path.dirname(a) != os.path.dirname(b):
            raise OSError(errno.EXDEV, "The system cannot move the file to a different disk drive")
        real(a, b)
    monkeypatch.setattr(pages.os, "replace", replace)
    (tmp_path / "t").mkdir()
    src, dst = tmp_path / "t" / "new.pdf", tmp_path / "old.pdf"
    src.write_bytes(b"new")
    dst.write_bytes(b"old")
    pages.replace_file(str(src), str(dst))
    assert dst.read_bytes() == b"new" and not src.exists() and not list(tmp_path.glob("*.folio-tmp"))


def test_ocr_dialog_offers_no_downloads():
    """Greek and English are part of the installer: the dialog must not send anyone to download models."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QPushButton
    from folio.ui.dialogs.ocr import OcrOptions

    class Settings(dict):
        def get_json(self, k, d=None):
            return self.get(k, d)
    app = QApplication.instance() or QApplication([])
    w = OcrOptions(Settings())
    texts = [x.text() for cls in (QLabel, QPushButton) for x in w.findChildren(cls)]
    texts += [c.itemText(i) for c in w.findChildren(QComboBox) for i in range(c.count())]
    assert not [t for t in texts if "download" in t.lower() and "nothing to download" not in t.lower()]
    if "folio" in ENGINES:
        assert {"ell", "eng"} <= set(w.languages())
    assert app is not None


def test_ancient_accents_only_in_ancient_text():
    """Modern text must not get breathings (a search for "Αρ." would miss "Ἀρ."); quotations keep theirs."""
    from folio.core.ocr.neural import settle_accents, to_modern
    assert to_modern("Ἀρ.") == "Αρ." and to_modern("κατὰ") == "κατά" and to_modern("τὸν") == "τον"
    assert to_modern("ἡμέρᾳ") == "ημέρα" and to_modern("Μαΐου") == "Μαΐου" and to_modern("τοῦ") == "του"
    modern = ["Ο", "αριθμός", "του", "τιμολογίου", "είναι", "γραμμένος", "επάνω", "δεξιά"]
    quote = ["Ἐν", "ἀρχῇ", "ἦν", "ὁ", "Λόγος", "καὶ", "ὁ", "Λόγος", "ἦν", "πρὸς", "τὸν", "Θεόν"]
    assert settle_accents([["Ἀρ.", "τιμολογίου"], *[modern] * 6])[0] == ["Αρ.", "τιμολογίου"]
    page = settle_accents([modern] * 9 + [quote] + [modern] * 9)
    assert page[9] == quote and page[0] == modern
    assert settle_accents([quote, ["Ἀρχή"]]) == [quote, ["Ἀρχή"]]
