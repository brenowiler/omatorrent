"""Descobre idiomas de áudio/legenda a partir do nome de um release.

É heurística: quem manda é o nome que o uploader deu. Assim que o começo do
arquivo chega, as faixas reais são lidas com ffprobe e, se preciso, ouvidas (ver tracks.py).

O nome vira uma sequência de palavras (idioma, "sub", "dub", "dual"...) e a
posição decide: idioma perto de "sub" é legenda, os demais são áudio.
"""
import re

# código: (nome na interface, ISO 639 e variantes, palavras por extenso, siglas em nomes de release)
# Siglas em minúsculas valem com qualquer caixa ("iTA", "Eng"); em maiúsculas, só assim,
# porque também são palavras comuns ("por", "it", "de", "fin").
_TABLE = {
    "pt-BR": ("Português (BR)", "pt-br pob ptbr pb por-br", "brazilian brasileiro brasil", "ptbr pob"),
    "pt": ("Português", "pt por pt-pt", "portuguese português portugues", "POR PT"),
    "en": ("Inglês", "en eng en-us en-gb", "english inglês ingles", "eng EN"),
    "es": ("Espanhol", "es spa es-419 es-es es-mx es-la spa-la spl spn", "spanish español espanol espanhol castellano latino", "spa ESP ES"),
    "fr": ("Francês", "fr fre fra fr-fr fr-ca", "french truefrench français francais francês frances", "fre fra vff vfq vf2 VF FR"),
    "it": ("Italiano", "it ita", "italian italiano", "ita IT"),
    "de": ("Alemão", "de ger deu", "german deutsch alemão alemao", "ger deu DE"),
    "ja": ("Japonês", "ja jpn", "japanese japonês japones", "jpn jap JP"),
    "ko": ("Coreano", "ko kor", "korean coreano", "kor KR"),
    "zh": ("Chinês", "zh chi zho zh-cn zh-tw zh-hk zht zhe cmn yue", "chinese mandarin cantonese chinês chines", "chi chs cht CN"),
    "ru": ("Russo", "ru rus", "russian russo", "rus RU"),
    "uk": ("Ucraniano", "uk ukr", "ukrainian ucraniano", "ukr"),
    "pl": ("Polonês", "pl pol", "polish polski polonês", "POL PL"),
    "nl": ("Holandês", "nl dut nld", "dutch holandês", "nld dut NL"),
    "sv": ("Sueco", "sv swe", "swedish sueco", "swe"),
    "tr": ("Turco", "tr tur", "turkish turco", "tur TR"),
    "ar": ("Árabe", "ar ara", "arabic árabe", "ARA"),
    "he": ("Hebraico", "he heb", "hebrew hebraico", "heb"),
    "hi": ("Hindi", "hi hin", "hindi", "HIN"),
    "ro": ("Romeno", "ro ron rum", "romanian romeno", "RON RUM RO"),
    "cs": ("Tcheco", "cs ces cze", "czech tcheco", "cze ces CZ"),
    "sk": ("Eslovaco", "sk slk slo", "slovak eslovaco", "SLK SK"),
    "hu": ("Húngaro", "hu hun", "hungarian húngaro", "HUN HU"),
    "el": ("Grego", "el ell gre", "greek grego", "GRE GR"),
    "da": ("Dinamarquês", "da dan", "danish dinamarquês", "DAN DK"),
    "fi": ("Finlandês", "fi fin", "finnish finlandês", "FIN"),
    "no": ("Norueguês", "no nor nob nno nb nn", "norwegian norueguês", "NOR"),
    "bg": ("Búlgaro", "bg bul", "bulgarian búlgaro", "BUL"),
    "hr": ("Croata", "hr hrv", "croatian croata", "HRV"),
    "sr": ("Sérvio", "sr srp scc", "serbian sérvio", "SRP"),
    "sl": ("Esloveno", "sl slv", "slovenian esloveno", "SLV"),
    "ca": ("Catalão", "ca cat", "catalan català catalão", ""),
    "fa": ("Persa", "fa fas per", "persian farsi persa", ""),
    "id": ("Indonésio", "id ind", "indonesian indonésio", "INDO"),
    "ms": ("Malaio", "ms msa may", "malay malaio", ""),
    "th": ("Tailandês", "th tha", "thai tailandês", "THA"),
    "vi": ("Vietnamita", "vi vie", "vietnamese vietnamita", "VIE"),
    "ta": ("Tâmil", "ta tam", "tamil", "TAM"),
    "te": ("Télugo", "te tel", "telugu", "TEL"),
    "ml": ("Malaiala", "ml mal", "malayalam", ""),
    "bn": ("Bengali", "bn ben", "bengali bangla", ""),
}
NAMES = {code: row[0] for code, row in _TABLE.items()}
ISO = {code: f"{row[1]} {row[2]}" for code, row in _TABLE.items()}  # aceitos em campos de idioma
_ISO = {code: lang for lang, codes in ISO.items() for code in codes.split()}
_WORD = {w: lang for lang, row in _TABLE.items() for w in row[2].split()}
_ABBR = {w: lang for lang, row in _TABLE.items() for w in row[3].split()}
_ORDER = list(NAMES)

_FLAGS = {"BR": "pt-BR", "PT": "pt", "GB": "en", "US": "en", "AU": "en", "CA": "en", "ES": "es", "MX": "es", "AR": "es",
          "FR": "fr", "IT": "it", "DE": "de", "AT": "de", "JP": "ja", "KR": "ko", "CN": "zh", "TW": "zh", "HK": "zh",
          "RU": "ru", "UA": "uk", "PL": "pl", "NL": "nl", "SE": "sv", "TR": "tr", "SA": "ar", "IL": "he", "IN": "hi",
          "RO": "ro", "CZ": "cs", "SK": "sk", "HU": "hu", "GR": "el", "DK": "da", "FI": "fi", "NO": "no", "BG": "bg",
          "HR": "hr", "RS": "sr", "SI": "sl", "IR": "fa", "ID": "id", "MY": "ms", "TH": "th", "VN": "vi"}
_FLAG = re.compile("[\U0001F1E6-\U0001F1FF]{2}")

# Idioma antes do ano, episódio, resolução ou origem costuma ser parte do título
# ("The Italian Job 1969 1080p"). Colchetes antes disso ainda contam.
_MARK = re.compile(
    r"(?<![^\W_])(?:(?:19|20)\d\d|S\d{1,2}(?:[ ._-]?E\d+)?|\d{1,2}x\d{2}|(?:480|540|576|720|1080|1440|2160)[pi]|4K|UHD|"
    r"\d{1,2}[ªaº]?[ ._]temporada|WEB(?:[ ._-]?(?:DL|Rip))?|BluRay|Blu-Ray|B[DR]Rip|HDRip|DVDRip|DVD\d?|HDTV|HDCAM|"
    r"[xh][ .]?26[45]|HEVC|XviD)(?![^\W_])", re.I)
_SITE = re.compile(r"(?:https?://|www\.)[^\s\])]+", re.I)
_EXT = re.compile(r"\.(?:mkv|mp4|avi|m4v|ts|srt|torrent)$", re.I | re.M)

_KINDS = [  # ordem importa
    ("legendado", r"legendad[oa]s?"),
    ("subbed", r"(?:hard|fan)?subbed"),
    ("multisub", r"m(?:ulti|ultiple)?[ ._-]?sub(?:title)?s?"),
    ("esub", r"e-?subs?"),
    ("vostfr", r"vostfr|subfrench"),
    ("sub", r"(?:hard|soft)?subs?|subtitles?|subtitulad[oa]|subt[ií]tulos?|legendas?|leg|💬|📝|🗨️?|CC"),
    ("dublado", r"dublad[oa]s?|dublagem|nacional"),
    ("dub", r"dub|dubbed|dubs"),
    ("dual", r"(?:dual|dupl[oa]|multi|tri)[ ._-]?(?:[aá]udios?|lang(?:uage)?s?)|dual|multi"),
    ("audio", r"[aá]udios?|idiomas?|languages?|🔊|🎧|🗣️?|🎙️?"),
]
_KIND = [(k, re.compile(rf"(?:{rx})", re.I)) for k, rx in _KINDS]
_GLUED = re.compile(r"(?:(?P<a>sub|legenda|leg|dub)[ ._-]?)?(?P<l>[A-Za-z]{2,3}(?:-?br)?)(?P<b>subs?|dub)?", re.I)
_TOKEN = re.compile(
    r"(?:dual|dupl[oa]|multi|tri)[ ._-](?:[aá]udios?|lang(?:uage)?s?)(?![^\W_])|(?:multi|multiple|m)[ ._-]sub(?:title)?s?(?![^\W_])|"
    r"[A-Za-zÀ-ÿ]+-[A-Za-z]{2}(?![^\W_])|[^\W_]+|[🔊🎧🗣🎙💬📝🗨]", re.I)
_PT_BR = re.compile(r"(?<![^\W_])(?:pt|por)[ ._-]?br(?![^\W_])", re.I)
_PT_PT = re.compile(r"(?<![^\W_])(?:pt|por)[ ._-]pt(?![^\W_])", re.I)
_BRAZIL = re.compile(r"(?<![^\W_])(?:temporadas?|epis[oó]dios?|complet[oa]|áudio|dublad[oa]|legendad[oa]|nacional|legendas?)(?![^\W_])", re.I)
_FILLER = {"e", "em", "and", "in", "with", "com", "the", "de", "pgs", "srt", "ass", "sdh", "forced", "full"}


def normalize(code):
    """Código ou nome de idioma -> código interno (None se desconhecido)."""
    return _ISO.get(str(code or "").strip().lower().replace("_", "-"))


def _language(word):
    low = word.lower()
    return _WORD.get(low) or _ABBR.get(word) or _ABBR.get(low) or (_ISO.get(low) if "-" in low else None)


def _classify(word):
    """-> [(tipo, valor)]; uma palavra colada como "PLSUB" rende duas."""
    if word.startswith("\0"):
        return [("lang", word[1:])]
    lang = _language(word)
    if lang:
        return [("lang", lang)]
    for kind, rx in _KIND:
        if rx.fullmatch(word):
            return [(kind, word)]
    m = _GLUED.fullmatch(word)
    if m and (m["a"] or m["b"]):
        lang = _language(m["l"].upper())
        if lang:
            mark = "dub" if "dub" in (m["a"] or "", m["b"] or "") or (m["a"] or m["b"]).lower() == "dub" else "sub"
            return [(mark, word), ("lang", lang)] if m["a"] else [("lang", lang), ("only_" + mark, word)]
    if "-" in word:  # "iTA-EN", "Dual-BR": trata cada lado
        return [x for part in word.split("-") for x in _classify(part)]
    return [("filler" if word.lower() in _FILLER else "other", word)]


def _tokens(text, loose=False):
    """[(tipo, valor, separador anterior)]"""
    text = _PT_PT.sub(" \0pt\0 ", _PT_BR.sub(" \0pt-BR\0 ", text))
    text = re.sub(r"(?<![^\W_])\d[x×](?=[A-Za-z]{3}(?![^\W_]))", " ", text)  # "2xUkr": duas faixas
    text = _FLAG.sub(lambda m: f" \0{_FLAGS[c]}\0 " if (c := "".join(
        chr(ord(x) - 0x1F1E6 + 65) for x in m[0])) in _FLAGS else " ", text)
    out, end = [], 0
    for m in re.finditer(r"\0[^\0]+\0|" + _TOKEN.pattern, text, re.I):
        word, sep = m[0].rstrip("\0"), text[end:m.start()]
        end = m.end()
        items = _classify(word)
        if loose and items[0][0] in ("other", "filler") and normalize(word):
            items = [("lang", normalize(word))]
        for i, (kind, value) in enumerate(items):
            out.append([kind, value, "" if i else sep])
    # Depois de "Legendas:" qualquer código serve, mesmo minúsculo: "legendas: pt, en".
    for i, (kind, _, _) in enumerate(out):
        if kind in ("sub", "audio") and i + 1 < len(out) and ":" in out[i + 1][2]:
            for t in out[i + 1:]:
                if t[0] in ("other", "filler") and normalize(t[1]) and "\n" not in t[2]:
                    t[:2] = "lang", normalize(t[1])
                elif t[0] != "lang":
                    break
    return out


def _after(tokens, i):
    """Índices dos idiomas em sequência logo após o marcador i."""
    out = []
    for j in range(i + 1, len(tokens)):
        kind, _, sep = tokens[j]
        if "\n" in sep or "|" in sep:
            break
        if kind == "lang":
            out.append(j)
        elif kind != "filler":
            break
    return out


def _before(tokens, i, used):
    """O idioma logo antes do marcador, mais os ligados a ele por + / &."""
    out, j = [], i - 1
    while j >= 0 and tokens[j][0] == "filler":
        j -= 1
    while j >= 0 and tokens[j][0] == "lang" and j not in used and not re.search(r"[\n|]", tokens[j + 1][2]):
        if out and not re.search(r"[+/&]", tokens[j + 1][2]):
            break
        out.append(j)
        j -= 1
    return out


def _read(tokens):
    audio, subs, used, multi, dubbed = set(), set(), set(), False, False

    def give(target, indexes):
        target.update(tokens[j][1] for j in indexes)
        used.update(indexes)
        return bool(indexes)

    for i, (kind, _, _) in enumerate(tokens):
        if kind in ("sub", "multisub"):
            if not give(subs, _after(tokens, i)) and kind == "sub":  # em "KOR.Multi.Subs", KOR é o áudio
                give(subs, _before(tokens, i, used))
        elif kind == "legendado":
            if not give(subs, _after(tokens, i)):
                subs.add("pt-BR")
        elif kind in ("subbed", "only_sub"):
            give(subs, _before(tokens, i, used)[:1])
        elif kind == "esub":
            subs.add("en")
        elif kind == "vostfr":
            subs.add("fr")
        elif kind == "dublado":
            dubbed = True
        elif kind in ("dub", "audio", "only_dub"):
            after = _after(tokens, i)
            colon = after and ":" in tokens[i + 1][2]  # "Áudio: X", mas "Korean Audio, English Subtitles"
            give(audio, after if colon else _before(tokens, i, used) or after)
        elif kind == "dual":
            multi = True
    audio |= {v for j, (k, v, _) in enumerate(tokens) if k == "lang" and j not in used}
    if dubbed and "pt" not in audio:
        audio.add("pt-BR")
    return audio, subs, multi


def _sorted(langs):
    langs = langs - {"pt"} if "pt-BR" in langs else langs
    return sorted(langs, key=_ORDER.index)


def _unmix(rest):
    """Separa filas longas de bandeiras sem rótulo: addons juntam ali áudio e legendas. -> (texto, idiomas)"""
    lines, mixed = [], set()
    for line in rest.split("\n"):
        found = {_FLAGS[c] for m in _FLAG.finditer(line)
                 if (c := "".join(chr(ord(x) - 0x1F1E6 + 65) for x in m[0])) in _FLAGS}
        if len(found) > 4 and not re.search(r"[🔊🎧🗣🎙💬📝🗨]|[aá]udios?\s*:|(?:sub|legenda)s?\s*:", line, re.I):
            mixed |= found
            line = _FLAG.sub(" ", line)
        lines.append(line)
    return "\n".join(lines), mixed


def detect(name, title=""):
    """-> {"audio", "subs": [...], "multi": bool, "guess": bool, "mixed": bool}

    `title`: título já conhecido, ignorado na análise. `guess` indica que o português foi
    deduzido do contexto ("Dual Áudio" num nome em português), não declarado. `mixed`: as
    legendas vieram de uma lista que não separa áudio de legenda.
    """
    text = _EXT.sub("", _SITE.sub(" ", name))
    head, _, rest = text.partition("\n")
    rest, mixed = _unmix(rest)
    words = re.findall(r"[^\W_]+", title)
    known = 0
    if words:
        head, known = re.subn(r"^\W*" + r"[\W_]+".join(map(re.escape, words)) + r"(?![^\W_])", " ", head, count=1, flags=re.I)
    mark = _MARK.search(head, 0 if words else 1)
    title_part, info = (head[:mark.start()], head[mark.end():]) if mark else (head, "")
    # Do trecho do título só valem colchetes, bandeiras e palavras que não deixam dúvida.
    kept = re.findall(r"[\[({]([^\])}]+)[\])}]", title_part) + _FLAG.findall(title_part)
    if known:  # o título já saiu: o que sobra antes do ano é informação
        kept = [title_part]
    outside = re.sub(r"[\[({][^\])}]+[\])}]", " ", title_part)
    kept += [m[0] for m in re.finditer(
        r"(?<![^\W_])(?:(?:dublad[oa]|legendad[oa]|dual[ ._-]?[aá]udio)(?:[ ._-]+(?:em[ ._-]+)?(?=(?P<l>[^\W_]+(?:-br)?)))?)", outside, re.I)]
    tokens = _tokens(" | ".join(kept) + " | " + info + "\n" + rest)
    audio, subs, multi = _read(tokens)
    if mixed:  # quase sempre são as legendas; o áudio, só conferindo
        subs, multi = subs | mixed, multi or not audio
    guess = multi and not audio and bool(_BRAZIL.search(text))
    if guess:
        audio.add("pt-BR")
    return {"audio": _sorted(audio), "subs": _sorted(subs), "multi": multi, "guess": guess, "mixed": bool(mixed)}


def from_field(value):
    """Campo de idioma livre, como o `language` do Internet Archive -> (áudio, legendas)."""
    text = ", ".join(map(str, value)) if isinstance(value, list) else str(value or "")
    tokens = _tokens(text, loose=True)
    audio, subs, _ = _read(tokens)
    if re.search(r"\b(?:silent|mudo|intertitles|no dialog(?:ue)?|english titles)\b", text, re.I):
        return set(), subs | audio  # filme mudo: o idioma citado é o dos letreiros
    return audio, subs


def track(tags):
    """Idioma de uma faixa real. Desempata pt/pt-BR pelo título: "Português (Brasil)"."""
    code, title = normalize(tags.get("language")), str(tags.get("title") or "")
    found, _, _ = _read(_tokens(title))
    if code == "pt" and "pt-BR" in found:
        return "pt-BR"
    return code or (next(iter(found)) if len(found) == 1 else "")
