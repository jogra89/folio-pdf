"""OCR language codes (Tesseract style) with display names and Windows (BCP-47) equivalents."""
from __future__ import annotations

import locale

NAMES = {
    "afr": "Afrikaans", "amh": "Amharic", "ara": "Arabic", "asm": "Assamese", "aze": "Azerbaijani",
    "aze_cyrl": "Azerbaijani (Cyrillic)", "bel": "Belarusian", "ben": "Bengali", "bod": "Tibetan",
    "bos": "Bosnian", "bre": "Breton", "bul": "Bulgarian", "cat": "Catalan", "ceb": "Cebuano",
    "ces": "Czech", "chi_sim": "Chinese (Simplified)", "chi_sim_vert": "Chinese (Simplified, vertical)",
    "chi_tra": "Chinese (Traditional)", "chi_tra_vert": "Chinese (Traditional, vertical)", "chr": "Cherokee",
    "cos": "Corsican", "cym": "Welsh", "dan": "Danish", "deu": "German", "deu_latf": "German (Fraktur)",
    "div": "Dhivehi", "dzo": "Dzongkha", "ell": "Greek", "eng": "English", "enm": "English (Middle)",
    "epo": "Esperanto", "equ": "Math / equations", "est": "Estonian", "eus": "Basque", "fao": "Faroese",
    "fas": "Persian", "fil": "Filipino", "fin": "Finnish", "fra": "French", "frm": "French (Middle)",
    "fry": "Frisian", "gla": "Scottish Gaelic", "gle": "Irish", "glg": "Galician", "grc": "Greek (Ancient)",
    "guj": "Gujarati", "hat": "Haitian", "heb": "Hebrew", "hin": "Hindi", "hrv": "Croatian",
    "hun": "Hungarian", "hye": "Armenian", "iku": "Inuktitut", "ind": "Indonesian", "isl": "Icelandic",
    "ita": "Italian", "ita_old": "Italian (Old)", "jav": "Javanese", "jpn": "Japanese",
    "jpn_vert": "Japanese (vertical)", "kan": "Kannada", "kat": "Georgian", "kat_old": "Georgian (Old)",
    "kaz": "Kazakh", "khm": "Khmer", "kir": "Kyrgyz", "kmr": "Kurdish (Kurmanji)", "kor": "Korean",
    "lao": "Lao", "lat": "Latin", "lav": "Latvian", "lit": "Lithuanian", "ltz": "Luxembourgish",
    "mal": "Malayalam", "mar": "Marathi", "mkd": "Macedonian", "mlt": "Maltese", "mon": "Mongolian",
    "mri": "Maori", "msa": "Malay", "mya": "Burmese", "nep": "Nepali", "nld": "Dutch", "nor": "Norwegian",
    "oci": "Occitan", "ori": "Odia", "pan": "Punjabi", "pol": "Polish", "por": "Portuguese", "pus": "Pashto",
    "que": "Quechua", "ron": "Romanian", "rus": "Russian", "san": "Sanskrit", "sin": "Sinhala",
    "slk": "Slovak", "slv": "Slovenian", "snd": "Sindhi", "spa": "Spanish", "spa_old": "Spanish (Old)",
    "sqi": "Albanian", "srp": "Serbian (Cyrillic)", "srp_latn": "Serbian (Latin)", "sun": "Sundanese",
    "swa": "Swahili", "swe": "Swedish", "syr": "Syriac", "tam": "Tamil", "tat": "Tatar", "tel": "Telugu",
    "tgk": "Tajik", "tha": "Thai", "tir": "Tigrinya", "ton": "Tongan", "tur": "Turkish", "uig": "Uyghur",
    "ukr": "Ukrainian", "urd": "Urdu", "uzb": "Uzbek", "uzb_cyrl": "Uzbek (Cyrillic)", "vie": "Vietnamese",
    "yid": "Yiddish", "yor": "Yoruba",
}

# Tesseract code -> BCP-47 primary language subtag (Windows OCR)
BCP47 = {
    "ara": "ar", "bul": "bg", "ces": "cs", "chi_sim": "zh-Hans", "chi_tra": "zh-Hant", "dan": "da",
    "deu": "de", "ell": "el", "eng": "en", "fin": "fi", "fra": "fr", "hrv": "hr", "hun": "hu", "ita": "it",
    "jpn": "ja", "kor": "ko", "nld": "nl", "nor": "nb", "pol": "pl", "por": "pt", "ron": "ro", "rus": "ru",
    "slk": "sk", "slv": "sl", "spa": "es", "srp": "sr-Cyrl", "srp_latn": "sr-Latn", "swe": "sv", "tur": "tr",
    "ukr": "uk", "heb": "he", "hin": "hi", "tha": "th", "vie": "vi",
}
FROM_BCP47 = {v.split("-")[0].lower(): k for k, v in BCP47.items() if "-" not in v}
FROM_BCP47.update({"zh": "chi_sim", "sr": "srp_latn", "nb": "nor", "no": "nor"})

HIDDEN = {"osd", "equ"}


# names shown when the interface is in Greek (the languages offered first)
NAMES_EL = {"eng": "Αγγλικά", "ell": "Ελληνικά", "grc": "Αρχαία ελληνικά", "deu": "Γερμανικά", "fra": "Γαλλικά",
            "spa": "Ισπανικά", "ita": "Ιταλικά", "por": "Πορτογαλικά", "nld": "Ολλανδικά", "rus": "Ρωσικά",
            "tur": "Τουρκικά", "pol": "Πολωνικά", "ara": "Αραβικά", "chi_sim": "Κινεζικά (απλοποιημένα)",
            "chi_tra": "Κινεζικά (παραδοσιακά)", "jpn": "Ιαπωνικά", "bul": "Βουλγαρικά", "ron": "Ρουμανικά",
            "sqi": "Αλβανικά", "srp": "Σερβικά", "mkd": "Σλαβομακεδονικά", "ukr": "Ουκρανικά", "lat": "Λατινικά",
            "swe": "Σουηδικά", "dan": "Δανικά", "nor": "Νορβηγικά", "fin": "Φινλανδικά", "ces": "Τσεχικά",
            "hun": "Ουγγρικά", "heb": "Εβραϊκά"}


def display_name(code: str, interface: str = "en") -> str:
    if interface == "el" and code in NAMES_EL:
        return NAMES_EL[code]
    if code.startswith("script/"):
        return f"{code.split('/', 1)[1]} script (any language)"
    return NAMES.get(code, code)


def bcp47_to_code(tag: str) -> str:
    primary = tag.split("-")[0].lower()
    return FROM_BCP47.get(primary, primary)


def _windows_languages() -> list[str]:
    """Languages set up in Windows (Settings > Time & language), e.g. ["en-US", "el"]."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\International\User Profile") as k:
            return list(winreg.QueryValueEx(k, "Languages")[0])
    except (ImportError, OSError, TypeError):
        return []


def default_languages(available: list[str]) -> list[str]:
    """English plus the languages of this PC when available (e.g. Greek when Greek is set up in Windows)."""
    want = ["eng"]
    try:
        loc = (locale.getlocale()[0] or locale.getdefaultlocale()[0] or "").lower()
    except Exception:
        loc = ""
    try:
        import ctypes
        lcid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
        loc = locale.windows_locale.get(lcid, loc).lower()
    except Exception:
        pass
    sys_code = FROM_BCP47.get(loc.split("_")[0].split("-")[0])
    if sys_code and sys_code != "eng":
        want.insert(0, sys_code)
    for tag in _windows_languages():
        code = FROM_BCP47.get(tag.split("-")[0].lower())
        if code and code not in want and len(want) < 3:
            want.insert(0, code)
    if want == ["eng"]:
        want.insert(0, "ell")      # Greek and English are built in: both work from the first page
    picked = [c for c in want if c in available]
    return picked or available[:1]
