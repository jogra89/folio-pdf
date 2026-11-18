"""Protection: passwords & permissions, redaction (manual, search, patterns), sanitising."""
from __future__ import annotations

import re

import pymupdf as fitz

PERMISSIONS = [  # key, label, PDF permission bit
    ("print", "Printing", fitz.PDF_PERM_PRINT),
    ("print_hq", "High-quality printing", fitz.PDF_PERM_PRINT_HQ),
    ("copy", "Copying text and images", fitz.PDF_PERM_COPY),
    ("modify", "Changing the document", fitz.PDF_PERM_MODIFY),
    ("annotate", "Commenting", fitz.PDF_PERM_ANNOTATE),
    ("form", "Filling in forms", fitz.PDF_PERM_FORM),
    ("assemble", "Inserting, deleting, rotating pages", fitz.PDF_PERM_ASSEMBLE),
    ("accessibility", "Screen readers", fitz.PDF_PERM_ACCESSIBILITY),
]
ALL_PERMS = 0
for _k, _l, _bit in PERMISSIONS:
    ALL_PERMS |= _bit


def allowed_actions(doc: fitz.Document) -> set[str]:
    """Permission keys the document currently grants (all of them when it is not restricted)."""
    perms = doc.permissions if doc.is_pdf else -1
    return {k for k, _l, bit in PERMISSIONS if perms & bit}


def security_settings(user_pw: str = "", owner_pw: str = "", allowed: set[str] | None = None) -> dict:
    """Arguments for PdfDocument.security (applied when saving). AES-256 encryption."""
    allowed = {k for k, _l, _b in PERMISSIONS} if allowed is None else allowed
    perms = 0
    for key, _label, bit in PERMISSIONS:
        if key in allowed:
            perms |= bit
    if not user_pw and not owner_pw:
        raise ValueError("Enter at least one password")
    return {"encryption": fitz.PDF_ENCRYPT_AES_256, "user_pw": user_pw or None,
            "owner_pw": owner_pw or user_pw, "permissions": perms}


def remove_security() -> dict:
    return {"encryption": fitz.PDF_ENCRYPT_NONE}


# ------------------------------------------------------------------ redaction
PATTERNS = {
    "Email addresses": r"[\w.+-]+@[\w-]+\.[\w.-]+",
    "Phone numbers": r"(?<!\w)(?:\+\d{1,3}[\s.-]?)?(?:\(\d{1,4}\)[\s.-]?)?\d{2,4}(?:[\s.-]?\d{2,4}){2,3}(?!\w)",
    "Credit card numbers": r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)",
    "IBAN": r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,7}(?:\s?[A-Z0-9]{1,4})?\b",
    "Dates": r"\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b",
    "Greek VAT number (ΑΦΜ)": r"(?<!\d)\d{9}(?!\d)",
    "Greek ID card (ΑΔΤ)": r"\b[Α-ΩA-Z]{1,2}\s?\d{6}\b",
    "Web addresses": r"\bhttps?://\S+|\bwww\.\S+",
}


def find_matches(page: fitz.Page, pattern: str, regex: bool = True, case_sensitive: bool = False) -> list:
    """Rectangles (unrotated page coords) of all matches of a text or regex on the page."""
    from folio.core.search import SearchOptions, search_page
    opts = SearchOptions(pattern, case_sensitive=case_sensitive, regex=regex, ignore_accents=not regex)
    rects = []
    try:
        for hit in search_page(page, opts):
            rects.extend(hit.rects)
    except ValueError:
        raise
    return rects


def mark(page: fitz.Page, rects, fill=(0, 0, 0), text: str = "") -> int:
    for r in rects:
        page.add_redact_annot(fitz.Rect(r), text=text or None, fill=fill, text_color=(1, 1, 1),
                              fontsize=0 if not text else 8, cross_out=True)
    return len(rects)


def pending_count(doc: fitz.Document) -> int:
    return sum(1 for page in doc for a in page.annots(types=[fitz.PDF_ANNOT_REDACT]))


def apply(doc: fitz.Document, images: str = "pixels", graphics: bool = True) -> int:
    """Permanently remove everything under redaction marks. images: "pixels" (blank only the covered
    pixels), "remove" (drop touched images) or "none"."""
    img_mode = {"pixels": fitz.PDF_REDACT_IMAGE_PIXELS, "remove": fitz.PDF_REDACT_IMAGE_REMOVE,
                "none": fitz.PDF_REDACT_IMAGE_NONE}[images]
    gfx = fitz.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED if graphics else fitz.PDF_REDACT_LINE_ART_NONE
    pages = 0
    for page in doc:
        if any(True for _ in page.annots(types=[fitz.PDF_ANNOT_REDACT])):
            page.apply_redactions(images=img_mode, graphics=gfx, text=fitz.PDF_REDACT_TEXT_REMOVE)
            pages += 1
    return pages


def sanitize(doc: fitz.Document, metadata: bool = True, javascript: bool = True, embedded_files: bool = True,
             hidden_text: bool = True, comments: bool = False, links: bool = False, forms: bool = False,
             thumbnails: bool = True) -> None:
    """Remove hidden information (Acrobat's "Sanitize document")."""
    if comments:
        for page in doc:
            for a in list(page.annots()):
                if a.type[0] not in (fitz.PDF_ANNOT_LINK, fitz.PDF_ANNOT_WIDGET):
                    page.delete_annot(a)
    doc.scrub(attached_files=embedded_files, clean_pages=True, embedded_files=embedded_files,
              hidden_text=hidden_text, javascript=javascript, metadata=metadata, redactions=True,
              remove_links=links, reset_fields=forms, reset_responses=comments, thumbnails=thumbnails,
              xml_metadata=metadata)
    if metadata:
        doc.set_metadata({})


def search_matches(doc: fitz.Document, query: str = "", patterns: list[str] = (), pages=None,
                   case_sensitive: bool = False, whole_words: bool = False, regex: bool = False,
                   progress=None, limit: int = 20000) -> list[tuple[int, str, list, str]]:
    """[(page, matched text, rects, context)] for a text/regex query and/or named patterns - the
    result list of "Find & Redact" where the user can untick matches before marking them."""
    from folio.core.search import SearchOptions, search_page
    queries = []
    if query.strip():
        queries.append(SearchOptions(query, case_sensitive=case_sensitive, whole_words=whole_words, regex=regex,
                                     ignore_accents=not regex))
    for name in patterns:
        queries.append(SearchOptions(PATTERNS.get(name, name), regex=True, ignore_accents=False))
    sel = list(pages if pages is not None else range(doc.page_count))
    out: list[tuple[int, str, list]] = []
    for i, pno in enumerate(sel):
        if progress is not None and i % 10 == 0:
            progress(i, len(sel), f"Searching page {pno + 1}")
        page = doc[pno]
        seen: list[fitz.Rect] = []
        for opts in queries:
            for hit in search_page(page, opts):
                rects = [fitz.Rect(r) for r in hit.rects]
                if not rects or any(r == s for r in rects for s in seen):  # same words via 2 patterns
                    continue
                seen.extend(rects)
                before, match, after = (" ".join(s.split()) for s in hit.context)
                context = ("…" + before[-40:] + " " if before else "") + f"[{match}]" + \
                    (" " + after[:40] + "…" if after else "")
                out.append((pno, hit.context[1], rects, context))
                if len(out) >= limit:
                    return out
    return out


def redact_patterns(doc: fitz.Document, patterns: list[str], pages=None, fill=(0, 0, 0)) -> int:
    n = 0
    for pno in (pages or range(doc.page_count)):
        page = doc[pno]
        rects = []
        for pat in patterns:
            rx = PATTERNS.get(pat, pat)
            rects += find_matches(page, rx, regex=True)
        n += mark(page, rects, fill)
    return n


def validate_regex(pattern: str) -> str | None:
    try:
        re.compile(pattern)
        return None
    except re.error as e:
        return str(e)
