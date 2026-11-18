"""Script consistency for OCR output.

OCR engines often return look-alike characters from the wrong script: Tesseract writes the MICRO
SIGN (µ) instead of Greek mu (μ) and Latin H instead of Greek Eta (Η). They look identical but
break search ("μήνα" would not find "µήνα"). We map ambiguous letters to the script of the word
(or of the line when the word itself is ambiguous).
"""
from __future__ import annotations

import unicodedata
from collections import Counter
from functools import lru_cache

_LAT_GR = ("ABEHIKMNOPTXYZo", "ΑΒΕΗΙΚΜΝΟΡΤΧΥΖο")
_LAT_CY = ("ABCEHKMOPTXaceopxy", "АВСЕНКМОРТХасеорху")
TO_GREEK = str.maketrans(_LAT_GR[0] + "µ", _LAT_GR[1] + "μ")
GREEK_TO_LATIN = str.maketrans(_LAT_GR[1], _LAT_GR[0])
TO_CYRILLIC = str.maketrans(*_LAT_CY)
CYRILLIC_TO_LATIN = str.maketrans(_LAT_CY[1], _LAT_CY[0])
AMBIGUOUS = set(_LAT_GR[0] + _LAT_GR[1] + _LAT_CY[0] + _LAT_CY[1] + "µ")

LANG_SCRIPT = {"ell": "Greek", "grc": "Greek", "rus": "Cyrillic", "ukr": "Cyrillic", "bul": "Cyrillic",
               "srp": "Cyrillic", "mkd": "Cyrillic", "bel": "Cyrillic", "kaz": "Cyrillic", "tat": "Cyrillic",
               "tgk": "Cyrillic", "uzb_cyrl": "Cyrillic", "aze_cyrl": "Cyrillic", "kir": "Cyrillic",
               "mon": "Cyrillic", "ara": "Arabic", "fas": "Arabic", "urd": "Arabic", "heb": "Hebrew",
               "chi_sim": "Han", "chi_tra": "Han", "jpn": "Han", "kor": "Hangul", "tha": "Thai"}


def language_script(code: str) -> str:
    return LANG_SCRIPT.get(code, "Latin")


@lru_cache(maxsize=8192)
def char_script(ch: str) -> str | None:
    if not ch.isalpha():
        return None
    if ch == "µ":
        return "Greek"
    name = unicodedata.name(ch, "")
    for s in ("GREEK", "CYRILLIC", "LATIN", "ARABIC", "HEBREW", "HANGUL", "THAI"):
        if name.startswith(s):
            return s.capitalize()
    if name.startswith(("CJK", "HIRAGANA", "KATAKANA")):
        return "Han"
    return "Other"


def dominant_script(texts) -> str | None:
    c = Counter()
    for t in texts:
        for ch in t:
            if ch not in AMBIGUOUS:
                s = char_script(ch)
                if s:
                    c[s] += 1
    return c.most_common(1)[0][0] if c else None


def fix_word(word: str, line_script: str | None) -> str:
    if not any(ch in AMBIGUOUS for ch in word):
        return word
    target = dominant_script([word]) or line_script
    if target == "Greek":
        return word.translate(TO_GREEK)
    if target == "Cyrillic":
        return word.translate(TO_CYRILLIC)
    if target == "Latin":
        return word.translate(GREEK_TO_LATIN).translate(CYRILLIC_TO_LATIN)
    return word


def fix_lines(lines) -> None:
    """In-place fix of engine Line/Word objects."""
    for line in lines:
        script = dominant_script(w.text for w in line.words)
        for w in line.words:
            w.text = fix_word(w.text, script)
