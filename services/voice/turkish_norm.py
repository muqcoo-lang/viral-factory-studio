"""Turkish text normalization, pronunciation dictionary, and linguistic guard for TTS/ASR.

Ensures natural Turkish reading of clock times (e.g. `23:59` / `23.59` -> `saat yirmi üç elli dokuz`),
numbers, ordinals, percentages, currencies, radio frequencies (MHz/kHz), and abbreviations,
while stripping unsupported bracketed emotion/stage tags so TTS engines never speak them literally.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

_UNITS = ["", "bir", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz"]
_TENS = ["", "on", "yirmi", "otuz", "kırk", "elli", "altmış", "yetmiş", "seksen", "doksan"]

_ORDINAL_SUFFIX = {
    "sıfır": "sıfırıncı",
    "bir": "birinci",
    "iki": "ikinci",
    "üç": "üçüncü",
    "dört": "dördüncü",
    "beş": "beşinci",
    "altı": "altıncı",
    "yedi": "yedinci",
    "sekiz": "sekizinci",
    "dokuz": "dokuzuncu",
    "on": "onuncu",
    "yirmi": "yirminci",
    "otuz": "otuzuncu",
    "kırk": "kırkıncı",
    "elli": "ellinci",
    "altmış": "altmışıncı",
    "yetmiş": "yetmişinci",
    "seksen": "sekseninci",
    "doksan": "doksanıncı",
    "yüz": "yüzüncü",
    "bin": "bininci",
}

_MONTHS_TR: dict[int, str] = {
    1: "ocak",
    2: "şubat",
    3: "mart",
    4: "nisan",
    5: "mayıs",
    6: "haziran",
    7: "temmuz",
    8: "ağustos",
    9: "eylül",
    10: "ekim",
    11: "kasım",
    12: "aralık",
}

_ABBREVIATIONS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bT\.C\.", re.UNICODE), "Türkiye Cumhuriyeti"),
    (re.compile(r"\bTBMM\b", re.UNICODE), "te be me me"),
    (re.compile(r"\bTÜBİTAK\b", re.UNICODE), "Tübitak"),
    (re.compile(r"\bABD\b", re.UNICODE), "a be de"),
    (re.compile(r"\bAEK['’]?(ın|in|un|ün|nın|nin|nun|nün|a|e|ya|ye|da|de|ta|te|dan|den|tan|ten)\b", re.UNICODE), r"a e ka'\1"),
    (re.compile(r"\bUEFA['’]?(ın|in|un|ün|nın|nin|nun|nün|a|e|ya|ye|da|de|ta|te|dan|den|tan|ten)\b", re.UNICODE), r"u e fa'\1"),
    (re.compile(r"\bTFF['’]?(ın|in|un|ün|nın|nin|nun|nün|a|e|ya|ye|da|de|ta|te|dan|den|tan|ten)\b", re.UNICODE), r"te fe fe'\1"),
    (re.compile(r"\bNBA['’]?(ın|in|un|ün|nın|nin|nun|nün|a|e|ya|ye|da|de|ta|te|dan|den|tan|ten)\b", re.UNICODE), r"en bi ey'\1"),
    (re.compile(r"\bFIFA['’]?(ın|in|un|ün|nın|nin|nun|nün|a|e|ya|ye|da|de|ta|te|dan|den|tan|ten)\b", re.UNICODE), r"fifa'\1"),
    (re.compile(r"\bAEK\b", re.UNICODE), "a e ka"),
    (re.compile(r"\bUEFA\b", re.UNICODE), "u e fa"),
    (re.compile(r"\bFIFA\b", re.UNICODE), "fifa"),
    (re.compile(r"\bTFF\b", re.UNICODE), "te fe fe"),
    (re.compile(r"\bNBA\b", re.UNICODE), "en bi ey"),
    (re.compile(r"\bF1\b", re.UNICODE), "formula bir"),
    (re.compile(r"\bOPAP\b", re.UNICODE), "opap"),
    (re.compile(r"\bNASA\b", re.UNICODE), "nasa"),
    (re.compile(r"\bAI\b", re.UNICODE), "yapay zekâ"),
    (re.compile(r"\bDr\.", re.UNICODE), "Doktor"),
    (re.compile(r"\bProf\.", re.UNICODE), "Profesör"),
    (re.compile(r"\bvb\.", re.IGNORECASE | re.UNICODE), "ve benzeri"),
    (re.compile(r"\börn\.", re.IGNORECASE | re.UNICODE), "örneğin"),
    (re.compile(r"\bdk\.", re.IGNORECASE | re.UNICODE), "dakika"),
    (re.compile(r"\bsn\.", re.IGNORECASE | re.UNICODE), "saniye"),
    (re.compile(r"\bMHz\b"), "megahertz"),
    (re.compile(r"\bkHz\b"), "kilohertz"),
    (re.compile(r"\bHz\b"), "hertz"),
    (re.compile(r"\bkm\b", re.IGNORECASE), "kilometre"),
    (re.compile(r"\bcm\b", re.IGNORECASE), "santimetre"),
    (re.compile(r"\bmm\b", re.IGNORECASE), "milimetre"),
    (re.compile(r"\bkg\b", re.IGNORECASE), "kilogram"),
    (re.compile(r"\bTL\b"), "Türk lirası"),
    (re.compile(r"\b₺"), " Türk lirası "),
]

_TAG_STRIP_RE = re.compile(r"\[[^\]]{1,40}\]|<[^>]{1,40}>")
_ISO_DATE_RE = re.compile(r"\b((?:19|20)\d{2})-(0?[1-9]|1[0-2])-(0?[1-9]|[12]\d|3[01])\b")
_DATE_RE = re.compile(r"\b(0?[1-9]|[12]\d|3[01])[./](0?[1-9]|1[0-2])[./]((?:19|20)\d{2})\b")
_TIME_RE = re.compile(r"\b([01]?\d|2[0-3])[:\.]([0-5]\d)\b")
_PCT_PREFIX_RE = re.compile(r"(?:(?<=^)|(?<=[\s(\[“\"']))([+-])?%\s*(\d+(?:[.,]\d+)?)")
_PCT_SUFFIX_RE = re.compile(r"(?:(?<=^)|(?<=[\s(\[“\"']))([+-])?(\d+(?:[.,]\d+)?)\s*%")
_THOUSANDS_COMMA_RE = re.compile(r"\b(\d{1,3}(?:,\d{3})+)(?!\d)\b")
_DECIMAL_RE = re.compile(r"\b(\d+)[.,](\d+)\b")
_ORDINAL_RE = re.compile(r"\b(\d+)\.(?=\s+[A-Za-zÇĞİÖŞÜçğıöşü])")
_INT_RE = re.compile(r"\b(\d{1,12})\b")

# Common English leakage words that should never dominate a Turkish narration
_ENGLISH_STOPWORDS = {
    "the", "and", "that", "this", "with", "from", "would", "could", "should",
    "because", "there", "their", "about", "which", "where", "when", "what",
    "station", "frequency", "channel", "midnight", "decision", "choice",
}


def int_to_turkish(n: int) -> str:
    """Convert non-negative integer (0..999_999_999_999) into natural spoken Turkish."""
    if n < 0:
        return "eksi " + int_to_turkish(-n)
    if n == 0:
        return "sıfır"

    def _under_1000(val: int) -> str:
        parts: list[str] = []
        h, rem = divmod(val, 100)
        if h == 1:
            parts.append("yüz")
        elif h > 1:
            parts.append(f"{_UNITS[h]} yüz")
        t, u = divmod(rem, 10)
        if t:
            parts.append(_TENS[t])
        if u:
            parts.append(_UNITS[u])
        return " ".join(parts)

    scales = [(1_000_000_000, "milyar"), (1_000_000, "milyon"), (1_000, "bin"), (1, "")]
    out: list[str] = []
    rem = n
    for div, label in scales:
        chunk, rem = divmod(rem, div)
        if not chunk:
            continue
        if div == 1_000 and chunk == 1:
            out.append("bin")
        else:
            words = _under_1000(chunk)
            out.append(f"{words} {label}".strip())
    return " ".join(out)


def ordinal_to_turkish(n: int) -> str:
    base = int_to_turkish(n)
    parts = base.split()
    last = parts[-1]
    parts[-1] = _ORDINAL_SUFFIX.get(last, last + "inci")
    return " ".join(parts)


@dataclass
class TurkishNormalizationResult:
    original: str
    normalized: str
    stripped_tags: list[str] = field(default_factory=list)
    english_leakage_words: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def normalize_turkish_for_tts(text: str, *, preserve_sentence_punctuation: bool = True) -> TurkishNormalizationResult:
    """Normalize Turkish text for clean, natural neural TTS pronunciation without reading tags."""
    raw = unicodedata.normalize("NFC", (text or "").strip())
    stripped_tags = _TAG_STRIP_RE.findall(raw)
    cleaned = _TAG_STRIP_RE.sub(" ", raw)

    # Normalize fancy quotes and dashes to clean spoken pauses
    cleaned = cleaned.replace("“", '"').replace("”", '"').replace("’", "'").replace("—", ", ").replace("–", ", ")

    # 0. ISO dates (YYYY-MM-DD) & Turkish dates BEFORE clock times (so 2026-12-07 / 07.12.2026 NEVER read as digits/times!)
    def _repl_iso_date(m: re.Match[str]) -> str:
        yyyy = int(m.group(1))
        mm = int(m.group(2))
        dd = int(m.group(3))
        month_name = _MONTHS_TR.get(mm, int_to_turkish(mm))
        return f"{int_to_turkish(dd)} {month_name} {int_to_turkish(yyyy)}"

    cleaned = _ISO_DATE_RE.sub(_repl_iso_date, cleaned)

    def _repl_date(m: re.Match[str]) -> str:
        dd = int(m.group(1))
        mm = int(m.group(2))
        yyyy = int(m.group(3))
        month_name = _MONTHS_TR.get(mm, int_to_turkish(mm))
        return f"{int_to_turkish(dd)} {month_name} {int_to_turkish(yyyy)}"

    cleaned = _DATE_RE.sub(_repl_date, cleaned)

    # 1. Signed / unsigned percentages BEFORE clock times & decimals
    def _repl_pct(m: re.Match[str]) -> str:
        sign = m.group(1) or ""
        sign_w = "artı " if sign == "+" else ("eksi " if sign == "-" else "")
        num = m.group(2).replace(".", ",")
        if "," in num:
            a, b = num.split(",", 1)
            frac_w = " ".join(int_to_turkish(int(ch)) for ch in b) if len(b) > 1 and b.startswith("0") else int_to_turkish(int(b))
            return f"{sign_w}yüzde {int_to_turkish(int(a))} virgül {frac_w}"
        return f"{sign_w}yüzde {int_to_turkish(int(num))}"

    cleaned = _PCT_PREFIX_RE.sub(_repl_pct, cleaned)
    cleaned = _PCT_SUFFIX_RE.sub(_repl_pct, cleaned)

    # 2. Clock times: e.g. 23:59 or 23.59 -> yirmi üç elli dokuz (or 'sıfır sıfır' for 00:00)
    def _repl_time(m: re.Match[str]) -> str:
        hh = int(m.group(1))
        mm = int(m.group(2))
        if hh == 0 and mm == 0:
            return "sıfır sıfır"
        h_words = "sıfır" if hh == 0 else int_to_turkish(hh)
        if mm == 0:
            return f"{h_words} sıfır sıfır"
        m_words = (f"sıfır {int_to_turkish(mm)}" if mm < 10 else int_to_turkish(mm))
        return f"{h_words} {m_words}"

    cleaned = _TIME_RE.sub(_repl_time, cleaned)

    # 3. English thousands separators (e.g. 4,550 -> 4550) BEFORE decimals
    cleaned = _THOUSANDS_COMMA_RE.sub(lambda m: m.group(1).replace(",", ""), cleaned)

    # 4. Abbreviations & radio/measurement units
    for pat, repl in _ABBREVIATIONS:
        cleaned = pat.sub(repl, cleaned)

    # 5. Ordinals (e.g. "3. bölüm" -> "üçüncü bölüm")
    cleaned = _ORDINAL_RE.sub(lambda m: ordinal_to_turkish(int(m.group(1))), cleaned)

    # 6. Decimals (e.g. "104,7" or "274.5" -> "iki yüz yetmiş dört virgül beş")
    cleaned = _DECIMAL_RE.sub(
        lambda m: f"{int_to_turkish(int(m.group(1)))} virgül {int_to_turkish(int(m.group(2)))}",
        cleaned,
    )

    # 7. Plain integers
    cleaned = _INT_RE.sub(lambda m: int_to_turkish(int(m.group(1))), cleaned)

    # Collapse whitespace
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if preserve_sentence_punctuation:
        cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)

    # Check for English leakage words
    tokens = re.findall(r"[a-zA-ZçğıöşüÇĞİÖŞÜ]+", cleaned.lower())
    eng_hits = sorted({t for t in tokens if t in _ENGLISH_STOPWORDS})
    warnings: list[str] = []
    if stripped_tags:
        warnings.append(f"Desteklenmeyen sahne/duygu etiketleri temizlendi: {stripped_tags}")
    if eng_hits:
        warnings.append(f"Türkçe metinde İngilizce kelime sızıntısı tespit edildi: {eng_hits}")

    return TurkishNormalizationResult(
        original=raw,
        normalized=cleaned,
        stripped_tags=stripped_tags,
        english_leakage_words=eng_hits,
        warnings=warnings,
    )


def normalize_turkish_acronyms_for_ahenk(text: str) -> str:
    """Normalize uppercase Turkish/sports acronyms, apostrophe suffixes, and technical units before VoxCPM2/Ahenk trnorm."""
    cleaned = _TAG_STRIP_RE.sub(" ", str(text or ""))
    for pat, rep in _ABBREVIATIONS:
        cleaned = pat.sub(rep, cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned
