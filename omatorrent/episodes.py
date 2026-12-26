"""Reconhece episódios e temporadas em nomes de releases e de arquivos."""
import re
import unicodedata
from pathlib import PurePosixPath

NUM = r"0*(\d{1,3})(?![\dpi])"
SXE = re.compile(rf"(?<![^\W_])(?:[st]0*(\d{{1,2}})[ ._-]*ep?{NUM}(?:(?:[ ._-]*ep?|-){NUM})?|0*(\d{{1,2}})x{NUM}(?:-(?:\d{{1,2}}x)?{NUM})?)")
EPISODE = re.compile(rf"(?<![^\W_])(?:episod(?:io|e)s?|eps?|capitulo|cap)[ ._-]*{NUM}(?:[ ._]*(?:-|a|ao|ate)[ ._]*{NUM})?")
SEASON = re.compile(r"(?<![^\W_])(?:s0*(\d{1,2})(?:[ ._]*-?[ ._]*s0*(\d{1,2}))?|(?:temporadas?|seasons?|temp)[ ._-]*0*(\d{1,2})"
                    r"(?:[ ._]*(?:-|a|e|ate|to)[ ._]*0*(\d{1,2}))?|t0*(\d{1,2}))(?![^\W_])")
ORDINAL = re.compile(r"(?<!\d)0*(\d{1,2})[ao\u00aa\u00ba](?:[ ._]*(?:-|a|e|ate)[ ._]*0*(\d{1,2})[ao\u00aa\u00ba])?[ ._-]*temporada")
WHOLE = re.compile(r"(?:serie|series|colecao)[ ._-]*complet[ae]|complete[ ._-]*series|todas[ ._-]*as[ ._-]*temporadas")
YEAR = re.compile(r"(?<!\d)(?:19|20)\d\d(?!\d)")
AFTER = re.compile(r"(?:19|20)\d\d|\d{1,2}x\d+|\d{1,2}[ao\u00aa\u00ba]|[st]\d+(?:ep?\d+)*|us|uk|br|a|the|serie|series|season|temporadas?|temp|complet[ae]|dublad[ao]|dual|legendad[ao]|episodi?[oe]|ep\d*")


def fold(text):
    """Minúsculas sem acento, para comparar buscas."""
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))


def words(text):
    text = re.sub(r"['’`]", "", fold(text))
    return [w for w in re.sub(r"[\W_]+", " ", text).split() if w not in ("e", "and")]


def spans(groups):
    """(início, fim) de grupos de números; o fim é opcional."""
    a, b = int(groups[0]), int(groups[1] or groups[0])
    return a, max(a, b)


def seasons(text):
    out = []
    for m in SEASON.finditer(text):
        g = m.groups()
        out.append(spans(g[:2] if g[0] else g[2:4] if g[2] else (g[4], None)))
    return out + [spans(m.groups()) for m in ORDINAL.finditer(text)]


def match(name, season, episode):
    """"episode" se o nome é deste episódio, "pack" se é de um conjunto que o inclui, "" se não dá para afirmar."""
    text = fold(name)
    found = []
    for m in SXE.finditer(text):
        g = m.groups()
        found.append((int(g[0] or g[3]), *spans(g[1:3] if g[0] else g[4:6])))
    for s, a, b in found:
        if s == season and a <= episode <= b:
            return "episode" if a == b else "pack"
    if found:
        return ""
    inside = seasons(text)
    right = any(a <= season <= b for a, b in inside)
    if m := EPISODE.search(text):
        a, b = spans(m.groups())
        if not (right if inside else season == 1) or not a <= episode <= b:
            return ""
        return "episode" if a == b else "pack"
    return "pack" if right or (not inside and WHOLE.search(text)) else ""


def is_file(path, season, episode):
    """O arquivo contém este episódio? A temporada pode estar só na pasta."""
    path = PurePosixPath(path)
    name = fold(path.stem)
    if SXE.search(name):
        return bool(match(name, season, episode))  # inclui os duplos, como S01E01E02
    if not EPISODE.search(name):
        return False
    folder = "" if seasons(name) else next((p.name for p in path.parents if seasons(fold(p.name))), "")
    return bool(match(f"{folder} {name}", season, episode))


def about(name, titles, year=""):
    """O release é desta série? Evita séries homônimas ou que só contêm a palavra."""
    have = words(re.sub(r"^\W*\[[^\]]*\]", "", name))
    for title in titles:
        want = words(title)
        n = len(want)
        if not n:
            continue
        if n == 1:
            hit = have[:1] == want and (len(have) == 1 or AFTER.fullmatch(have[1]))
            rest = have[1:]
        else:
            at = next((i for i in range(len(have) - n + 1) if have[i:i + n] == want), None)
            hit, rest = at is not None, have[(at or 0) + n:]
        if hit:
            made = YEAR.search(" ".join(rest))
            if not (made and str(year)[:4].isdigit() and int(made[0]) < int(str(year)[:4]) - 1):
                return True
    return False
