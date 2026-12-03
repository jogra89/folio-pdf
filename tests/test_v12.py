import os

import pymupdf as fitz
import pytest

from folio.core import batch, certsign, compare, edit


def _doc(lines, size=12):
    d = fitz.open()
    p = d.new_page()
    for i, t in enumerate(lines):
        p.insert_text((72, 100 + i * size * 1.3), t, fontsize=size)
    return d


def test_sign_and_verify(tmp_path):
    pfx = str(tmp_path / "id.pfx")
    certsign.create_id(pfx, "test-pass-1", "Μαρία Παπαδοπούλου", organisation="Δοκιμή ΑΕ")
    out = str(tmp_path / "signed.pdf")
    certsign.sign(_doc(["Contract"]).tobytes(), out, pfx, "test-pass-1", 0, (72, 72, 260, 130), "Approved", "Αθήνα")
    res = certsign.verify(open(out, "rb").read())
    assert len(res) == 1 and res[0].intact and res[0].whole_file and res[0].signer == "Μαρία Παπαδοπούλου"
    assert not res[0].trusted                         # self-signed
    assert "Μαρία" in fitz.open(out)[0].get_text()    # visible stamp, Greek text
    broken = open(out, "rb").read().replace(b"/MediaBox[0 0 595 842]", b"/MediaBox[0 0 595 841]", 1)
    if broken != open(out, "rb").read():
        assert not certsign.verify(broken)[0].intact
    with pytest.raises(ValueError):
        certsign.load_signer(pfx, "wrong")
    d = fitz.open(out)                                # a later change is noticed
    d[0].insert_text((72, 300), "added later")
    d.saveIncr()
    d.close()
    assert not certsign.verify(open(out, "rb").read())[0].whole_file


def test_paragraph_reflow():
    d = _doc(["The quick brown fox jumps over the lazy", "dog and runs away into the dark for-", "est before night."])
    b = edit.text_block_at(d[0], (100, 112))
    assert b and "forest before night." in b["text"]
    r = edit.replace_block(d[0], b, "Ένα νέο κείμενο που είναι αρκετά μεγαλύτερο από το προηγούμενο και πρέπει να "
                                    "χωρέσει σε περισσότερες γραμμές, μέσα στο ίδιο πλάτος της παραγράφου.")
    text = " ".join(d[0].get_text().split())
    assert "quick" not in text and "πρέπει να χωρέσει" in text and "\u00a0" not in text
    assert max(w[2] for w in d[0].get_text("words")) <= b["bbox"].x1 + 4 and r.y1 > b["bbox"].y1


def test_move_image():
    d = _doc(["x"])
    pm = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 20, 20), False)
    pm.set_rect(pm.irect, (200, 30, 30))
    d[0].insert_image((100, 200, 160, 260), pixmap=pm)
    img = edit.image_at(d[0], (130, 230))
    edit.move_image(d[0], img, (300, 400, 420, 520))
    pix = d[0].get_pixmap()
    assert pix.pixel(360, 460)[0] > 150 and pix.pixel(360, 460)[1] < 90 and pix.pixel(130, 230) == (255, 255, 255)
    edit.move_image(d[0], edit.image_at(d[0], (360, 460)), None)
    assert d[0].get_pixmap().pixel(360, 460) == (255, 255, 255)


def test_visual_compare(tmp_path):
    a, b = _doc(["Same line", "Total 100"]), _doc(["Same line", "Total 900"])
    b[0].draw_rect((300, 500, 400, 600), fill=(0, 0, 1))
    b.new_page()
    pa, pb = str(tmp_path / "a.pdf"), str(tmp_path / "b.pdf")
    a.save(pa)
    b.save(pb)
    res = compare.visual_compare(pa, pb, str(tmp_path / "o.pdf"))
    assert res["different"] == [0, 1] and fitz.open(res["output"]).page_count == 2
    same = compare.visual_compare(pa, pa, str(tmp_path / "s.pdf"))
    assert same["different"] == []


def test_batch(tmp_path):
    files = []
    for n in ("one", "two"):
        _doc([f"File {n}"]).save(str(tmp_path / f"{n}.pdf"))
        files.append(str(tmp_path / f"{n}.pdf"))
    res = batch.run(files + [str(tmp_path / "missing.pdf")], str(tmp_path / "out"),
                    ["watermark", "numbers", "compress", "protect", "txt"], {"watermark": "DRAFT", "password": "secret1"})
    assert len(res["errors"]) == 1 and len(res["files"]) == 4
    d = fitz.open(os.path.join(res["dir"], "one.pdf"))
    assert d.needs_pass and d.authenticate("secret1")
    assert "DRAFT" in d[0].get_text() and "1 / 1" in d[0].get_text()
