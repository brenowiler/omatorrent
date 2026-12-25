"""Descobre idiomas de áudio/legenda a partir do nome de um release.

É heurística: quem manda é o nome que o uploader deu. Depois do download, as
faixas reais são lidas com ffprobe (ver engine.py).
"""
import re

NAMES = {
    "pt-BR": "Português (BR)", "pt": "Português (PT)", "en": "Inglês", "es": "Espanhol",
    "fr": "Francês", "it": "Italiano", "de": "Alemão", "ja": "Japonês", "ko": "Coreano",
    "zh": "Chinês", "ru": "Russo", "uk": "Ucraniano", "pl": "Polonês", "nl": "Holandês",
    "sv": "Sueco", "tr": "Turco", "ar": "Árabe", "he": "Hebraico", "hi": "Hindi",
}

# Códigos ISO 639-1/2 e nomes, como aparecem em addons, ffprobe e Internet Archive.
ISO = {
    "pt-BR": "pt-br pob ptbr pb", "pt": "pt por pt-pt portuguese português portugues",
    "en": "en eng en-us en-gb english", "es": "es spa es-419 es-es es-mx spl spanish español",
    "fr": "fr fre fra french français", "it": "it ita italian italiano",
    "de": "de ger deu german deutsch", "ja": "ja jpn japanese", "ko": "ko kor korean",
    "zh": "zh chi zho zh-cn zh-tw zht zhe chinese", "ru": "ru rus russian",
    "uk": "uk ukr ukrainian", "pl": "pl pol polish", "nl": "nl dut nld dutch",
    "sv": "sv swe swedish", "tr": "tr tur turkish", "ar": "ar ara arabic",
    "he": "he heb hebrew", "hi": "hi hin hindi",
}
_ISO = {code: lang for lang, codes in ISO.items() for code in codes.split()}

FLAGS = {
    "🇧🇷": "pt-BR", "🇵🇹": "pt", "🇬🇧": "en", "🇺🇸": "en", "🇪🇸": "es", "🇲🇽": "es", "🇫🇷": "fr",
    "🇮🇹": "it", "🇩🇪": "de", "🇯🇵": "ja", "🇰🇷": "ko", "🇨🇳": "zh", "🇹🇼": "zh", "🇷🇺": "ru",
    "🇺🇦": "uk", "🇵🇱": "pl", "🇳🇱": "nl", "🇸🇪": "sv", "🇹🇷": "tr", "🇸🇦": "ar", "🇮🇱": "he", "🇮🇳": "hi",
}

# Palavras inteiras (sem diferenciar maiúsculas) e siglas (só maiúsculas, porque
# "por" e "ita" minúsculos também são palavras comuns).
WORDS = {
    "pt-BR": r"pt[ ._-]?br|brazilian|brasileiro", "pt": r"pt[ ._-]pt|portugu[eê]se?|portugues",
    "en": r"english|ingl[eê]s", "es": r"spanish|espa[nñ]ol|castellano|latino",
    "fr": r"french|truefrench|fran[cç]ais|vostfr|vff", "it": r"italian[oa]?", "de": r"german|deutsch",
    "ja": r"japanese|japon[eê]s", "ko": r"korean", "zh": r"chinese|mandarin", "ru": r"russian",
    "uk": r"ukrainian", "pl": r"polish", "nl": r"dutch", "sv": r"swedish", "tr": r"turkish",
    "ar": r"arabic", "he": r"hebrew", "hi": r"hindi",
}
ABBR = {
    "pt-BR": "PTBR|POB", "pt": "POR|PT", "en": "ENG|EN", "es": "SPA|ESP|ES", "fr": "FRE|FRA|FR|VF",
    "it": "ITA|IT", "de": "GER|DEU|DE", "ja": "JPN|JAP|JA", "ko": "KOR", "zh": "CHI|CHS|CHT",
    "ru": "RUS", "uk": "UKR", "pl": "POL|PL", "nl": "NLD|DUT|NL", "sv": "SWE", "tr": "TUR",
    "ar": "ARA", "he": "HEB", "hi": "HIN",
}
_B, _E = r"(?<![^\W_])(?:", r")(?![^\W_])"  # fronteiras que tratam "_" e "." como separador
_WORD = {k: re.compile(_B + v + _E, re.I) for k, v in WORDS.items()}
_ABBR = {k: re.compile(_B + v + _E) for k, v in ABBR.items()}

# O título termina no ano, no episódio ou na resolução. Idioma antes disso
# costuma ser parte do nome ("The Italian Job 1969 1080p").
_MARK = re.compile(r"(?<!\d)(?:(?:19|20)\d\d|S\d{1,2}(?:E\d+)?|\d{3,4}p|4K)(?![^\W_])", re.I)
_TOK = r"(?:[A-Za-zÀ-ú]{2,12}(?:-[A-Za-z]{2})?)"
_SUBS = re.compile(
    r"(?<![^\W_])(?:multi[ ._-]?)?(?:sub(?:title)?s?|legendas?|leg)(?![^\W_])[\s:._\-\[(]*"
    r"(" + _TOK + r"(?:[\s,/+&._]+" + _TOK + r")*)?", re.I)


def normalize(code):
    return _ISO.get(str(code or "").strip().lower().replace("_", "-"))


def from_field(value):
    """Idiomas de um campo livre, como o `language` do Internet Archive."""
    values = value if isinstance(value, list) else re.split(r"[,;/&]", str(value or ""))
    out = {normalize(v) for v in values} - {None}
    for v in values:
        out |= {k for k, rx in _WORD.items() if rx.search(str(v))}
    return out


def _find(text):
    return {k for k in NAMES if _WORD[k].search(text) or _ABBR[k].search(text)}


def _one_portuguese(langs):
    return langs - {"pt"} if "pt-BR" in langs else langs


def detect(name):
    """-> {"audio": [...], "subs": [...], "multi": bool}"""
    audio, subs = set(), set()
    head = name.splitlines()[0] if name else ""
    mark = _MARK.search(name, 1)
    if mark:
        prefix = " ".join(re.findall(r"[\[(]([^\])]+)[\])]", name[:mark.start()]))
        text = prefix + " " + name[mark.end():]
    else:
        text = " ".join(re.findall(r"[\[(]([^\])]+)[\])]", name)) or ""
        text += name[len(head):]

    def take_subs(m):
        found, words = set(), re.split(r"[\s,/+&._]+", m.group(1) or "")
        used = 0
        for w in words:  # consome só a sequência de idiomas logo após "subs"
            hit = _find(w) or ({normalize(w)} - {None})
            if not hit:
                break
            found |= hit
            used += 1
        subs.update(found)
        return " " + " ".join(words[used:]) + " "

    text = _SUBS.sub(take_subs, text)
    # Também a ordem inversa: "ENG SUB", tratada quando nada veio depois de "sub".
    for m in re.finditer(r"(?<![^\W_])(" + _TOK + r")[ ._-](?:hard)?subs?(?![^\W_])", name, re.I):
        if not subs and (mark is None or m.start() >= mark.start()):
            hit = _find(m.group(1))
            if hit:
                subs |= hit
                text = re.sub(re.escape(m.group(1)), " ", text, count=1)
    audio |= _find(text)
    audio |= {lang for flag, lang in FLAGS.items() if flag in name}
    if re.search(_B + r"esubs?" + _E, name, re.I):
        subs.add("en")
    if re.search(_B + r"vostfr" + _E, name, re.I):
        subs.add("fr")
        audio.discard("fr")
    if re.search(_B + r"dublado|dublada|dublagem|nacional" + _E, name, re.I):
        audio.add("pt-BR")
    if re.search(_B + r"legendado|legendada" + _E, name, re.I):
        subs.add("pt-BR")
    multi = bool(re.search(_B + r"dual(?:[ ._-]?[aá]udio)?|multi(?:[ ._-]?(?:[aá]udio|lang))?" + _E, text, re.I))
    order = list(NAMES)
    return {"audio": sorted(_one_portuguese(audio), key=order.index),
            "subs": sorted(_one_portuguese(subs), key=order.index), "multi": multi}
