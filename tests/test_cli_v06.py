"""Command-line verbs added in v0.6: protect, unprotect, redact, watermark, number, compare."""
import pymupdf as fitz

from folio.cli import main


def _pdf(path, lines):
    doc = fitz.open()
    page = doc.new_page()
    for i, line in enumerate(lines):
        page.insert_text((72, 100 + 30 * i), line, fontsize=12)
    doc.save(str(path))
    return str(path)


def test_protect_and_unprotect(tmp_path):
    src = _pdf(tmp_path / "a.pdf", ["Hello"])
    out = str(tmp_path / "locked.pdf")
    assert main(["protect", src, "-o", out, "--open-password", "o1", "--permissions-password", "p1",
                 "--allow", "print"]) == 0
    d = fitz.open(out)
    assert d.needs_pass and d.authenticate("o1") == 2 and not d.permissions & fitz.PDF_PERM_COPY
    d.close()
    # editing commands keep the protection of a protected input
    assert main(["rotate", out, "90", "--password", "p1"]) == 0
    assert fitz.open(out).needs_pass
    # the open password alone cannot lift the restrictions
    assert main(["unprotect", out, "-o", str(tmp_path / "x.pdf"), "--password", "o1"]) == 2
    assert main(["unprotect", out, "-o", str(tmp_path / "plain.pdf"), "--password", "p1"]) == 0
    assert not fitz.open(tmp_path / "plain.pdf").needs_pass


def test_redact_watermark_number(tmp_path):
    src = _pdf(tmp_path / "b.pdf", ["Mail maria@example.com now.", "Call +30 210 123 4567 today."])
    assert main(["redact", src, "--pattern", "email", "--pattern", "phone"]) == 0
    text = fitz.open(src)[0].get_text()
    assert "maria" not in text and "4567" not in text and "Mail" in text and "today." in text
    assert main(["watermark", src, "--text", "DRAFT", "--opacity", "0.2"]) == 0
    assert main(["number", src, "--bates-prefix", "X-", "--bates-digits", "3", "--position", "bottom-right"]) == 0
    text = fitz.open(src)[0].get_text()
    assert "DRAFT" in text and "X-001" in text
    assert main(["redact", src, "--pattern", "nope"]) == 2


def test_compare_exit_code_and_report(tmp_path):
    a = _pdf(tmp_path / "v1.pdf", ["Total 100 euros."])
    b = _pdf(tmp_path / "v2.pdf", ["Total 120 euros."])
    report = tmp_path / "r.txt"
    assert main(["compare", a, b, "--report", str(report), "--marked", str(tmp_path / "m")]) == 1
    assert "“100” → “120”" in report.read_text(encoding="utf-8")
    assert len(list((tmp_path / "m").glob("*.pdf"))) == 2
    assert main(["compare", a, a]) == 0
