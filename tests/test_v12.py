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


def test_signature_report(tmp_path):
    pfx, out, two = (str(tmp_path / n) for n in ("id.pfx", "a.pdf", "b.pdf"))
    certsign.create_id(pfx, "test-pass-1", "Signer")
    certsign.sign(_doc(["Contract"]).tobytes(), out, pfx, "test-pass-1", 0, (72, 72, 260, 130), "100% agreed, 5%s")
    certsign.sign(open(out, "rb").read(), two, pfx, "test-pass-1", 0, (300, 72, 480, 130))
    assert [s.state for s in certsign.verify(open(two, "rb").read())] == ["unknown", "unknown"]
    d = fitz.open(out)
    d[0].insert_text((72, 300), "added later")
    d.saveIncr()
    d.close()
    assert certsign.verify(open(out, "rb").read())[0].state == "changed"
    raw = bytearray(open(two, "rb").read())
    raw[raw.find(b"stream") + 20] ^= 1
    assert {s.state for s in certsign.verify(bytes(raw))} == {"invalid"}


@pytest.mark.parametrize("user", ["open-me", ""])
def test_signing_keeps_the_password(tmp_path, user):
    pfx, locked, out = (str(tmp_path / n) for n in ("id.pfx", "l.pdf", "s.pdf"))
    certsign.create_id(pfx, "test-pass-1", "Signer")
    _doc(["Contract"]).save(locked, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw=user, owner_pw="own",
                            permissions=fitz.PDF_PERM_PRINT)
    certsign.sign(open(locked, "rb").read(), out, pfx, "test-pass-1", 0, (72, 72, 260, 130), pdf_password=user)
    d = fitz.open(out)
    assert bool(d.needs_pass) == bool(user) and d.authenticate(user) and "256" in d.metadata["encryption"]
    assert "Contract" in d[0].get_text() and certsign.verify(open(out, "rb").read(), user)[0].state == "unknown"


def test_editing_keeps_redaction_marks_and_links():
    d = _doc(["First line to edit", "", "", "", "", "SECRET"])
    p = d[0]
    p.add_redact_annot(fitz.Rect(70, 160, 300, 190))
    edit.add_link(p, fitz.Rect(70, 88, 170, 104), uri="https://example.org")
    edit.replace_line(p, edit.text_line_at(p, (100, 97)), "Changed line")
    edit.replace_block(p, edit.text_block_at(p, (100, 97)), "Changed again")
    assert "SECRET" in p.get_text() and "Changed again" in p.get_text() and len(p.get_links()) == 1
    assert [a.type[1] for a in p.annots()] == ["Redact"]
    p.apply_redactions()
    assert "SECRET" not in p.get_text()


def test_paragraph_alignment():
    d = fitz.open()
    p = d.new_page()
    p.insert_textbox((72, 100, 400, 200), "A centred heading that takes\ntwo lines ok", fontsize=14, align=1)
    b = edit.text_block_at(p, (220, 115))
    edit.replace_block(p, b, "Short")
    w = p.get_text("words")[0]
    assert abs((w[0] + w[2]) / 2 - 236) < 4


def test_moved_photo_is_not_recompressed():
    d = fitz.open()
    p = d.new_page()
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    im = cv2.resize(np.random.default_rng(1).integers(0, 255, (60, 80, 3), np.uint8), (1200, 900))
    p.insert_image((100, 200, 400, 425), stream=cv2.imencode(".jpg", im)[1].tobytes())
    before = len(d.tobytes(garbage=3, deflate=True))
    edit.move_image(p, edit.image_at(p, (200, 300)), (100, 500, 400, 725))
    assert len(d.tobytes(garbage=3, deflate=True)) < before * 1.1


def test_visual_compare_added_page(tmp_path):
    a, b = fitz.open(), fitz.open()
    for i in range(6):
        a.new_page().insert_text((72, 100), f"Page number {i} unique {i * 7919}", fontsize=30)
    b.insert_pdf(a)
    b.new_page(2).insert_text((72, 100), "INSERTED", fontsize=30)
    b[6].add_highlight_annot(fitz.Rect(72, 70, 200, 110))
    pa, pb = str(tmp_path / "a.pdf"), str(tmp_path / "Νέο.pdf")
    a.save(pa)
    b.save(pb)
    res = compare.visual_compare(pa, pb, str(tmp_path / "o.pdf"))
    assert res["different"] == [2, 6] and res["pages"] == 7
    o = fitz.open(res["output"])
    assert "Νέο.pdf" in o[0].get_text() and [t[1] for t in o.get_toc()] == ["Page 3: added", "Page 7: changed"]


def test_programs_are_not_taken_from_the_current_folder(tmp_path, monkeypatch):
    from folio import util
    (tmp_path / "gh.exe").write_bytes(b"x")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", f".{os.pathsep}{os.pathsep}")
    assert util.find_program("gh") is None or os.name != "nt"
    monkeypatch.setenv("PATH", str(tmp_path))
    assert util.find_program("gh")


def test_greek_texts_with_changing_parts():
    from folio.ui import i18n
    saved = dict(i18n._table), list(i18n._patterns)
    from folio.ui.i18n_el import TEXT
    try:
        for line in TEXT.strip().splitlines():
            en, sep, el = line.partition("=")
            if sep and "{" in en:
                assert en.count("{}") + en.count("{t}") == el.count("{}"), line
                i18n._patterns.append((*i18n._pattern(en), el.replace("\\n", "\n")))
            elif sep:
                i18n._table[i18n._key(en)] = el.strip()
        assert i18n.tr("Saved Έκθεση {1}.pdf") == "Αποθηκεύτηκε: Έκθεση {1}.pdf"
        assert i18n.tr("Rotated 1 page") == "Περιστράφηκαν σελίδες: 1" == i18n.tr("Rotated 1 pages")
        assert i18n.tr("Undid: Edit paragraph") == "Αναιρέθηκε: Επεξεργασία παραγράφου"
        assert i18n.tr("my file failed: x") == "my file failed: x"
        assert i18n.tr("Combined 3 files into A.pdf (9 pages, 1.2 MB)") == "Ενώθηκαν 3 αρχεία στο A.pdf (9 σελίδες, 1.2 MB)"
    finally:
        i18n._table.clear()
        i18n._table.update(saved[0])
        i18n._patterns[:] = saved[1]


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


def test_ocr_languages_follow_windows(monkeypatch):
    from folio.core.ocr import languages as L
    monkeypatch.setattr(L, "_windows_languages", lambda: ["en-US", "el"])
    assert set(L.default_languages(["eng", "ell", "deu"])) == {"eng", "ell"}
    assert L.default_languages(["eng"]) == ["eng"]
