"""Fontes de busca: addons do Stremio, Torznab (Jackett/Prowlarr) e Internet Archive."""
import asyncio
import hashlib
import html
import ipaddress
import json
import re
import time
import xml.etree.ElementTree as ET
from collections import OrderedDict
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urljoin, urlsplit

from aiohttp import ClientError, ClientTimeout

from . import episodes, lang
from .collections import COLLECTIONS
from .config import write_private
from .engine import AUDIO, VIDEO, pick_files
from .episodes import fold
from .tracks import Verdicts

KINDS = {"movie": "2000", "series": "5000", "audio": "3000", "all": "2000,5000,3000"}
MAX_BODY = 16 << 20
FEED_TTL = 1800
EDUPLAY = "https://eduplay.rnp.br/api/v1/"
EDUPLAY_SUBS = {"portugues": "pt-BR", "ingles": "en", "espanhol": "es"}
AI_GENERATED = 4  # valor de aiUsage no PeerTube


class SourceError(Exception):
    pass


async def read_limited(resp):
    body = bytearray()
    async for chunk in resp.content.iter_chunked(1 << 16):
        body += chunk
        if len(body) > MAX_BODY:
            raise SourceError("resposta grande demais")
    return bytes(body)


def quality(name):
    m = re.search(r"(?<!\d)(2160|1440|1080|720|576|480)[pi]", name, re.I)
    return m.group(1) + "p" if m else "4K" if re.search(r"\b(4k|uhd)\b", name, re.I) else ""


def size_from(text):
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*([KMGT])i?B\b", text, re.I)
    return int(float(m[1].replace(",", ".")) * 1024 ** (" KMGT".index(m[2].upper()))) if m else 0


def public_https(url):
    """O índice é aberto: um registro malicioso não pode apontar para a rede local."""
    parts = urlsplit(str(url or ""))
    host = parts.hostname or ""
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        return parts.scheme == "https" and "." in host and not host.endswith((".local", ".lan", ".internal", ".home", ".arpa"))


def episode_tag(season, episode):
    return f"S{int(season):02d}E{int(episode):02d}" if episode else ""


def to_int(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


class Sources:
    def __init__(self, cfg, http):
        self.cfg, self.http = cfg, http
        self.verdicts = Verdicts(cfg.dir / "idiomas.json") if hasattr(cfg, "dir") else None
        self.names_file = cfg.dir / "titulos.json" if hasattr(cfg, "dir") else None
        try:
            self.names = json.loads(self.names_file.read_text())
        except (AttributeError, OSError, ValueError):
            self.names = {}  # IMDb -> títulos em português
        self.feeds = {}  # url -> (validade, episódios)
        self.listings = {}  # item do Archive -> arquivos
        self.manifests = {}  # url -> (expira, manifest)
        # Links ficam no servidor (podem conter chave de API); o navegador só vê o id.
        self.items = OrderedDict()

    def remember(self, item):
        key = hashlib.sha1(json.dumps(item["link"], sort_keys=True).encode()).hexdigest()[:16]
        self.items[key] = item
        self.items.move_to_end(key)
        while len(self.items) > 5000:
            self.items.popitem(last=False)
        return {**{k: v for k, v in item.items() if k != "link"}, "id": key}

    def release(self, name, source, link, size=0, seeds=None, audio=(), subs=(), text="", title="", **extra):
        """`text`: descrição completa, quando houver. Idioma declarado pela fonte vence o deduzido."""
        # `title` pode ter vários nomes: vale o que abre o do release.
        names = [title] if isinstance(title, str) else list(title)
        head = fold(re.sub(r"[\W_]+", " ", re.sub(r"^\W*\[[^\]]*\]", "", name))).strip() + " "
        used = max((t for t in names if head.startswith(fold(re.sub(r"[\W_]+", " ", t)).strip() + " ")), key=len, default="")
        found = lang.detect(text or name, used or (names[0] if names else ""))
        if used and used != names[0] and not (found["audio"] or (found["subs"] and not found["mixed"]) or audio or subs):
            found.update(audio=["pt-BR"], guess=True)  # nome brasileiro, sem dizer legendado
        if audio and found["guess"]:
            found.update(audio=[], guess=False)
        order = list(lang.NAMES)
        item = {"name": name, "source": source, "link": link, "size": size, "seeds": seeds,
                "quality": quality(name), "multi": found["multi"], "guess": found["guess"],
                "audio": sorted({*found["audio"], *audio}, key=order.index),
                "subs": sorted({*found["subs"], *subs}, key=order.index), **extra}
        known = self.verdicts and self.verdicts.get(link)
        return self.remember({**item, **(self.checked(known) if known else {})})

    @staticmethod
    def checked(verdict):
        """O que foi lido no próprio arquivo vale mais que nome e descrição."""
        return {"audio": verdict["audio"], "silent": verdict["silent"], "guess": False, "multi": False, "checked": True}

    async def listen_url(self, link):
        """Endereço HTTP do áudio ou vídeo, para ouvir sem baixar. None se só existe por torrent."""
        if link.get("ref"):
            return await self.eduplay_url(link["ref"])
        url = link.get("listen") or link.get("http") or link.get("stream")
        if url or not link.get("url", "").startswith("https://archive.org/download/"):
            return url
        ident = link["url"].split("/")[4]
        data = await self.get_json(f"https://archive.org/metadata/{ident}/files")
        files = [(f["name"], to_int(f.get("size"))) for f in data.get("result") or [] if f.get("name")]
        for kinds in (VIDEO, AUDIO):
            media = [f for f in files if "." + f[0].rpartition(".")[2].lower() in kinds]
            if media:
                # A menor versão do arquivo principal tem o mesmo áudio e chega mais rápido.
                stem = max(media, key=lambda f: f[1])[0].rpartition(".")[0]
                stem = re.sub(r"(?:_512kb|_vbr|_64kb|\.ia|_hd)$", "", stem, flags=re.I)
                name = min((f for f in media if f[0].startswith(stem)), key=lambda f: f[1])[0]
                return f"https://archive.org/download/{ident}/{quote(name)}"
        raise SourceError("nenhum áudio ou vídeo neste item")

    # ---------- teste ----------
    def testable(self):
        """[(chave, nome)] de tudo que está ligado."""
        fixed = [("archive", "Internet Archive"), ("peertube", "PeerTube"), ("eduplay", "EduPlay")]
        return [x for x in fixed if self.cfg[x[0]]] \
            + [(f"addon:{i}", f"addon {urlsplit(u).hostname}") for i, u in enumerate(self.cfg["addons"])] \
            + [(f"torznab:{i}", t["name"]) for i, t in enumerate(self.cfg["torznab"])] \
            + [(f"podcast:{i}", self.feed_name(u)) for i, u in enumerate(self.cfg["podcasts"])]

    async def test(self, key, query):
        """Usa a fonte de verdade e conta o que voltou."""
        start, out = time.monotonic(), {"ok": True, "error": "", "note": "", "count": 0}
        try:
            async with asyncio.timeout(30):
                kind, _, n = key.partition(":")
                if kind == "addon":
                    out |= await self.test_addon(self.cfg["addons"][int(n)], query)
                else:
                    if kind == "podcast":
                        url = self.cfg["podcasts"][int(n)]
                        self.feeds.pop(url, None)
                        items = [self.episode(x) for x in await self.feed(url)]
                    elif kind == "torznab":
                        items = await self.torznab(self.cfg["torznab"][int(n)], query, "all")
                    elif kind in ("archive", "peertube"):
                        items = await getattr(self, kind)(query, "all")
                    else:
                        items = await self.eduplay(query)
                    known = sum(bool(x["audio"]) for x in items)
                    out |= {"count": len(items), "note": f"{len(items)} resultados, {known} com idioma" if items
                            else "respondeu, mas sem resultados"}
        except (SourceError, ClientError, TimeoutError, ValueError, KeyError, TypeError, AttributeError) as e:
            out |= {"ok": False, "error": str(e) if isinstance(e, SourceError) else
                    "não respondeu a tempo" if isinstance(e, TimeoutError) else f"falhou ({type(e).__name__})"}
        return {**out, "ms": round((time.monotonic() - start) * 1000)}

    async def test_addon(self, url, query):
        self.manifests.pop(url, None)
        m, notes, total = await self.manifest(url), [], 0
        # Obras em domínio público nos EUA e uma série antiga, comuns em qualquer catálogo.
        for resource, field, label in (("stream", "streams", "streams"), ("subtitles", "subtitles", "legendas")):
            for kind, id_ in (("movie", "tt0063350"), ("series", "tt0052520:1:1")):
                if self.supports(m, resource, kind, id_):
                    data = await self.get_json(urljoin(url, f"{resource}/{kind}/{id_}.json"))
                    total += len(data.get(field) or [])
                    notes.append(f"{len(data.get(field) or [])} {label} ({'filme' if kind == 'movie' else 'série'})")
        for c in m.get("catalogs") or []:
            extra = {e.get("name") for e in c.get("extra") or []} | set(c.get("extraSupported") or [])
            if "search" in extra:
                data = await self.get_json(urljoin(
                    url, f"catalog/{quote(str(c['type']))}/{quote(str(c['id']))}/search={quote(query, safe='')}.json"))
                total += len(data.get("metas") or [])
                notes.append(f"{len(data.get('metas') or [])} títulos ({c['type']})")
        return {"count": total, "note": ", ".join(notes) or "manifesto ok; este addon não tem busca para testar"}

    async def get(self, url, **kw):
        async with self.http.get(url, **kw) as r:
            if r.status != 200:
                raise SourceError(f"HTTP {r.status}")
            return await read_limited(r)

    async def get_json(self, url, **kw):
        try:
            data = json.loads(await self.get(url, **kw))
        except ValueError:
            raise SourceError("resposta não é JSON") from None
        if not isinstance(data, dict):
            raise SourceError("resposta inesperada")
        return data

    async def gather(self, jobs):
        """[(nome, corrotina)] -> (itens, erros). Uma fonte fora do ar não derruba as outras."""
        done = await asyncio.gather(*(j for _, j in jobs), return_exceptions=True)
        items, errors = [], []
        for (name, _), res in zip(jobs, done):
            if isinstance(res, Exception):
                # Só o tipo do erro: a mensagem do aiohttp pode trazer a URL com a chave.
                errors.append(f"{name}: {res if isinstance(res, SourceError) else type(res).__name__}")
            elif isinstance(res, BaseException):
                raise res
            else:
                items += res
        return items, errors

    # ---------- Stremio ----------
    @staticmethod
    def manifest_url(url):
        url = re.sub(r"^stremio://", "https://", url.strip())
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise SourceError("URL de addon inválida")
        return url if parts.path.endswith("/manifest.json") else url.rstrip("/") + "/manifest.json"

    async def manifest(self, url):
        hit = self.manifests.get(url)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        m = await self.get_json(url)
        if not m.get("id") or not isinstance(m.get("resources"), list):
            raise SourceError("manifest.json inválido")
        self.manifests[url] = (time.monotonic() + 3600, m)
        return m

    async def addons(self):
        async def one(url):
            try:
                m = await self.manifest(url)
                return url, m, None
            except Exception as e:
                return url, None, str(e) if isinstance(e, SourceError) else type(e).__name__
        return await asyncio.gather(*(one(u) for u in self.cfg["addons"]))

    @staticmethod
    def supports(m, resource, kind, id_):
        for r in m["resources"]:
            r = {"name": r} if isinstance(r, str) else r
            if r.get("name") == resource:
                types = r.get("types") or m.get("types") or []
                prefixes = r.get("idPrefixes") or m.get("idPrefixes")
                return kind in types and (not prefixes or any(id_.startswith(p) for p in prefixes))
        return False

    async def ask(self, resource, kind, id_, parse, extra=""):
        found = await self.addons()
        jobs, errors = [], []
        for url, m, err in found:
            if err:
                errors.append(f"{urlsplit(url).hostname}: {err}")
            elif self.supports(m, resource, kind, id_):
                async def job(url=url, m=m):
                    data = await self.get_json(urljoin(url, f"{resource}/{quote(kind)}/{quote(id_, safe=':')}{extra}.json"))
                    return parse(data, m)
                jobs.append((m.get("name", m["id"]), job()))
        items, more = await self.gather(jobs)
        return items, errors + more

    async def titles(self, query, kind):
        jobs = []
        for url, m, err in await self.addons():
            for c in (m or {}).get("catalogs") or []:
                extra = {e.get("name") for e in c.get("extra") or []} | set(c.get("extraSupported") or [])
                required = {e.get("name") for e in c.get("extra") or [] if e.get("isRequired")}
                if c.get("type") not in ("movie", "series") or kind not in ("all", c["type"]):
                    continue
                if "search" in extra and required <= {"search"}:
                    async def job(url=url, c=c):
                        data = await self.get_json(urljoin(
                            url, f"catalog/{quote(c['type'])}/{quote(str(c['id']))}/search={quote(query, safe='')}.json"))
                        return [{"id": str(x["id"]), "type": c["type"], "name": str(x["name"]),
                                 "year": str(x.get("releaseInfo") or x.get("year") or "")[:4],
                                 "poster": x.get("poster") or ""}
                                for x in data.get("metas") or [] if x.get("id") and x.get("name")]
                    jobs.append((m.get("name", ""), job()))
        items, errors = await self.gather(jobs)
        unique = {(x["type"], x["id"]): x for x in reversed(items)}
        return list(unique.values())[::-1], errors

    async def meta(self, kind, id_):
        metas, _ = await self.ask("meta", kind, id_, lambda d, m: [d["meta"]] if d.get("meta") else [])
        if not metas:
            return {}
        m = metas[0]
        return {"name": m.get("name", ""), "year": str(m.get("releaseInfo") or m.get("year") or "")[:4],
                "description": m.get("description") or "", "poster": m.get("poster") or "",
                "rating": m.get("imdbRating") or "", "runtime": m.get("runtime") or "",
                "genres": m.get("genres") or m.get("genre") or [],
                "videos": [{"id": str(v["id"]), "season": to_int(v.get("season")),
                            "episode": to_int(v.get("episode") or v.get("number")),
                            "name": v.get("name") or v.get("title") or ""}
                           for v in m.get("videos") or [] if v.get("id")]}

    def parse_streams(self, data, manifest, title=()):
        out = []
        for s in data.get("streams") or []:
            text = "\n".join(str(s[k]) for k in ("title", "description", "name") if s.get(k))
            hints = s.get("behaviorHints") or {}
            name = hints.get("filename") or text.splitlines()[0] if text or hints.get("filename") else "stream"
            if re.fullmatch(r"[0-9a-fA-F]{40}|[A-Za-z2-7]{32}", s.get("infoHash") or ""):
                trackers = [x[8:] for x in s.get("sources") or [] if x.startswith("tracker:")]
                link = {"hash": s["infoHash"], "trackers": trackers, "file": s.get("fileIdx")}
            elif str(s.get("url") or "").startswith(("http://", "https://")):
                link = {"stream": s["url"]}
            else:
                continue  # youtube, externalUrl etc.
            seeds = re.search(r"(?:👤|seed(?:er)?s?:?)\s*(\d+)", text, re.I)
            out.append(self.release(name, manifest.get("name", ""), link,
                                    size=to_int(hints.get("videoSize")) or size_from(text),
                                    seeds=int(seeds[1]) if seeds else None,
                                    text=text if not hints.get("filename") or name in text else f"{name}\n{text}",
                                    title=title, direct="stream" in link))
        return out

    async def subtitles(self, kind, id_):
        def parse(data, m):
            return [{"link": {"url": s["url"]}, "lang": lang.normalize(s.get("lang")) or str(s.get("lang")),
                     "name": s.get("movieReleaseName") or s.get("subtitleFileName") or str(s.get("id", "")),
                     "source": m.get("name", "")}
                    for s in data.get("subtitles") or []
                    if str(s.get("url") or "").startswith(("http://", "https://"))]
        items, errors = await self.ask("subtitles", kind, id_, parse)
        return items, errors

    async def local_titles(self, id_):
        """Títulos brasileiros na Wikidata. Lançamentos dublados costumam usar esse nome, não o original."""
        imdb = id_.split(":")[0]
        if not re.fullmatch(r"tt\d{5,12}", imdb):
            return []
        if imdb not in self.names:
            query = ("SELECT ?l WHERE { ?f wdt:P345 \"%s\". { ?f rdfs:label ?l } UNION { ?f skos:altLabel ?l } UNION "
                     "{ ?w schema:about ?f; schema:isPartOf <https://pt.wikipedia.org/>; schema:name ?l } "
                     "FILTER(LANG(?l) IN (\"pt-br\", \"pt\")) }" % imdb)
            try:
                data = await self.get_json("https://query.wikidata.org/sparql", params={"query": query}, timeout=ClientTimeout(total=5),
                                           headers={"Accept": "application/sparql-results+json"})
                rows = sorted((b["l"] for b in data["results"]["bindings"]), key=lambda x: x.get("xml:lang") != "pt-br")
            except (SourceError, ClientError, TimeoutError, KeyError, TypeError):
                return []  # sem o título traduzido a busca segue com os outros
            # "Título (filme)" é desambiguação da Wikipédia.
            self.names[imdb] = list(dict.fromkeys(re.sub(r"\s*\([^)]*\)$", "", x["value"]) for x in rows))[:4]
            if self.names_file:
                write_private(self.names_file, json.dumps(self.names, ensure_ascii=False).encode())
        return self.names[imdb]

    async def streams(self, kind, id_, name, year, season, episode, audio="", subs="", typed=""):
        tag = episode_tag(season, episode)
        local = await self.local_titles(id_) if "pt-BR" in (audio, subs) else []
        # O que a pessoa digitou só serve se for um título, não um pedaço dele.
        # "V: Visitantes" completa um título curto como "V", que sozinho acha de tudo.
        known, wrote = {" ".join(episodes.words(t)) for t in (name, *local)}, " ".join(episodes.words(typed))
        if " " in wrote and wrote not in known and (not local or all(" " not in t for t in known) and wrote.split()[0] in known):
            local = [typed, *local]
        titles = list({re.sub(r"[\W_]+", " ", fold(t)): t for t in reversed([name, *local])}.values())[::-1][:3]
        (a, e1), (b, e2) = await asyncio.gather(
            self.ask("stream", kind, id_, lambda d, m: self.parse_streams(d, m, titles)),
            self.releases(f"{name} {tag or year}".strip(), kind, audio, subs, titles, year if kind == "movie" else "", tag or year,
                          (int(season or 0), int(episode), year) if episode else None))
        return a + b, e1 + e2

    def only_episode(self, items, titles, season, episode, year):
        """Dos torrents achados por texto, só os deste episódio ou os pacotes que o contêm."""
        out = []
        for r in items:
            kind = episodes.match(r["name"], season, episode)
            if not kind or not episodes.about(r["name"], titles, year):
                continue
            if kind == "pack":  # baixa só o episódio; o resto do pacote fica de fora
                item = self.items[r["id"]]
                r = self.with_link(item, {**item["link"], "episode": [season, episode]}, pack=True)
            out.append(r)
        return out

    def with_link(self, item, link, **changes):
        known = self.verdicts and self.verdicts.get(link)
        return self.remember({**item, "link": link, **changes, **(self.checked(known) if known else {})})

    async def archive_episode(self, query, kind, audio, title, titles, season, episode, year):
        """Itens do Archive costumam trazer a série inteira: mostra só o arquivo do episódio."""
        found = [r for r in await self.archive(query, kind, audio, title) if episodes.about(r["name"], titles, year)]

        async def one(r):
            item = self.items[r["id"]]
            ident = item["link"]["url"].split("/")[4]
            try:
                if ident not in self.listings:
                    data = await self.get_json(f"https://archive.org/metadata/{ident}/files", timeout=ClientTimeout(total=10))
                    self.listings[ident] = [(f["name"], to_int(f.get("size"))) for f in data.get("result") or [] if f.get("name")]
                    while len(self.listings) > 200:
                        self.listings.pop(next(iter(self.listings)))
            except (SourceError, ClientError, TimeoutError, AttributeError, KeyError, TypeError):
                return None
            files = self.listings[ident]
            hits = [files[i] for i in pick_files(files, {"season": season, "episode": episode}) or ()
                    if "." + files[i][0].rpartition(".")[2].lower() in VIDEO]
            # Um vídeo só, sem número, vale apenas se o nome do item disser o episódio.
            if not hits or not (episodes.is_file(hits[0][0], season, episode)
                                or episodes.match(item["name"], season, episode) == "episode"):
                return None
            name, size = max(hits, key=lambda f: f[1])
            link = {**item["link"], "listen": f"https://archive.org/download/{ident}/{quote(name)}", "episode": [season, episode]}
            return self.with_link(item, link, name=f"{name.rpartition('/')[2]}  ({item['name']})", size=size,
                                  quality=quality(name) or item["quality"])
        return [r for r in await asyncio.gather(*(one(r) for r in found[:12])) if r]

    # ---------- Torrents por texto ----------
    @staticmethod
    def queries(query, audio, subs, titles, suffix):
        """Buscas a fazer em cada indexador: até quatro, da mais geral à mais específica."""
        out = [query]
        if "pt-BR" in (audio, subs):  # nomes brasileiros trazem o idioma por extenso
            word = "dublado" if audio == "pt-BR" else "legendado"
            for t in titles[1:] or [query]:
                base = f"{t} {suffix}".strip() if titles[1:] else t
                out += [f"{t} {word}", base]
            if titles[1:]:
                out.append(f"{titles[0]} {word}")
        return list(dict.fromkeys(out))[:4]

    async def releases(self, query, kind, audio="", subs="", titles=(), year="", suffix="", episode=None):
        """`titles`: nomes de um título já escolhido, o original primeiro. `episode`: (temporada, episódio, ano da série)."""
        titles, jobs = list(titles), []
        if self.cfg["archive"] and episode:
            jobs += [("Internet Archive", self.archive_episode(query, kind, audio, t, titles, *episode)) for t in titles]
        elif self.cfg["archive"]:
            jobs += [("Internet Archive", self.archive(query, kind, audio, t, year)) for t in titles or [""]]
        if self.cfg["peertube"] and not titles and kind != "series":  # filmes de catálogo não estão lá
            jobs.append(("PeerTube", self.peertube(query, kind, audio)))
        if self.cfg["eduplay"] and not titles and kind in ("all", "movie"):
            jobs.append(("EduPlay", self.eduplay(query)))
        if not titles and kind in ("all", "audio"):
            jobs += [(self.feed_name(u), self.podcast(u, query)) for u in self.cfg["podcasts"]]
        for t in self.cfg["torznab"]:
            jobs += [(t["name"], self.torznab(t, q, kind, titles, episode)) for q in self.queries(query, audio, subs, titles, suffix)]
        items, errors = await self.gather(jobs)
        unique = {x["id"]: x for x in items}
        ranked = sorted(unique.values(), key=lambda x: (not x.get("pack"), x["seeds"] or 0), reverse=True)
        return ranked, list(dict.fromkeys(errors))

    async def torznab(self, t, query, kind, title=(), episode=None):
        body = await self.get(t["url"], params={"t": "search", "q": query, "cat": KINDS[kind], "apikey": t["key"]})
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            raise SourceError("resposta não é Torznab") from None
        if root.tag == "error":
            raise SourceError(root.get("description") or "erro do indexador")
        out = []
        for item in root.iter("item"):
            attrs = {a.get("name"): a.get("value") for a in item if a.tag.endswith("}attr")}
            enclosure = item.find("enclosure")
            url = attrs.get("magneturl") or (enclosure.get("url") if enclosure is not None else "") or item.findtext("link")
            if not url:
                continue
            audio, subs = lang.from_field(attrs.get("language"))
            named = lang.from_field(attrs.get("subs"))
            out.append(self.release(
                item.findtext("title") or "?", item.findtext("jackettindexer") or item.findtext("prowlarrindexer") or t["name"],
                {"url": url}, size=to_int(item.findtext("size") or attrs.get("size")),
                seeds=to_int(attrs.get("seeders")), audio=audio, subs=subs | named[0] | named[1], title=title))
        return self.only_episode(out, title, *episode) if episode else out

    async def archive(self, query, kind, audio="", title="", year=""):
        words = re.sub(r"[^\w\s]", " ", title or query)
        media = {"audio": "audio", "all": "movies OR audio"}.get(kind, "movies")
        if not words.strip():
            return []
        q = f'title:({" AND ".join(words.split())}) AND mediatype:({media})'
        if year.isdigit():
            # Muitos envios só trazem o ano no nome, ou nem isso.
            q += f" AND (year:{year} OR title:{year} OR (*:* AND NOT year:[* TO *]))"
        if audio in lang.ISO:
            codes = lang.ISO[audio].split() + (lang.ISO["pt"].split() if audio == "pt-BR" else [])
            # Quem não informa o idioma também entra: a interface oferece conferir.
            q += " AND (language:(" + " OR ".join(f'"{c}"' for c in codes) + ") OR (*:* AND NOT language:[* TO *]))"
        return await self.archive_query(q, 50, title)

    async def collection(self, name):
        _, _, q = COLLECTIONS[name]
        return await self.archive_query(q, 120)

    async def archive_query(self, q, rows, title=""):
        params = [("q", q + ' AND format:"Archive BitTorrent"'), ("rows", str(rows)), ("output", "json"),
                  ("sort[]", "downloads desc")]
        params += [("fl[]", f) for f in ("identifier", "title", "language", "item_size", "year", "mediatype",
                                         "avg_rating", "num_reviews", "downloads")]
        data = await self.get_json("https://archive.org/advancedsearch.php", params=params)
        out = []
        for d in (data.get("response") or {}).get("docs") or []:
            ident, name = d["identifier"], d.get("title") or d["identifier"]
            name = name[0] if isinstance(name, list) else str(name)
            if d.get("year") and str(d["year"]) not in name:
                name += f" ({d['year']})"
            audio_langs, subs = lang.from_field(d.get("language"))
            try:
                rating = float(d.get("avg_rating") or 0)
            except (TypeError, ValueError):
                rating = 0
            out.append(self.release(
                name, "Internet Archive",
                {"url": f"https://archive.org/download/{quote(ident)}/{quote(ident)}_archive.torrent"},
                size=to_int(d.get("item_size")), audio=audio_langs, subs=subs, title=title,
                rating=rating, votes=to_int(d.get("num_reviews")) if rating else 0, popularity=to_int(d.get("downloads")),
                webseed=True, kind="audio" if d.get("mediatype") == "audio" else "movie"))
        return out

    async def archive_hashes(self, ident):
        data = await self.get_json(f"https://archive.org/metadata/{quote(ident)}/files")
        return {f["name"]: f.get("md5") for f in data.get("result") or [] if f.get("name")}

    # ---------- PeerTube ----------
    async def peertube(self, query, kind, audio=""):
        """Vídeos de todas as instâncias indexadas pelo SepiaSearch, com idioma declarado pelo autor."""
        params = [("search", query), ("count", "30"), ("sort", "-match"), ("nsfw", "false"), ("isLive", "false")]
        if audio:
            params.append(("languageOneOf[]", audio.split("-")[0]))
        if kind == "audio":
            params.append(("categoryOneOf[]", "1"))  # Música
        data = await self.get_json("https://sepiasearch.org/api/v1/search/videos", params=params)
        words = fold(query).split()
        found = []
        for v in data.get("data") or []:
            text = fold(" ".join([v.get("name") or "", v.get("description") or "", *(v.get("tags") or [])]))
            # O índice devolve aproximações demais e uma enxurrada de vídeo gerado por IA.
            if all(w in text for w in words) and (v.get("aiUsage") or {}).get("id") != AI_GENERATED \
                    and public_https(v.get("url")):
                found.append(v)

        async def detail(v):
            base = "https://" + urlsplit(v["url"]).netloc
            try:
                url = f"{base}/api/v1/videos/{quote(str(v['uuid']))}"
                return self.peertube_release(v, await self.get_json(url, timeout=ClientTimeout(total=5)), url)
            except (SourceError, ClientError, TimeoutError, AttributeError, KeyError, TypeError):
                return None  # instância fora do ar ou de versão incompatível não afeta as demais
        return [r for r in await asyncio.gather(*(detail(v) for v in found[:20])) if r]

    def peertube_release(self, v, d, url):
        playlists = d.get("streamingPlaylists") or []
        files = (d.get("files") or []) + [f for p in playlists for f in p.get("files") or []]
        # Em HLS o áudio pode vir em arquivo separado: esses torrents seriam mudos.
        whole = [f for f in files if f.get("torrentUrl") and f.get("hasAudio") is not False and f.get("hasVideo") is not False]
        height = lambda f: to_int((f.get("resolution") or {}).get("id"))  # noqa: E731
        best = max(whole, key=lambda f: (height(f) <= 1080, height(f)), default=None)
        if best:
            link = {"url": best["torrentUrl"]}
        elif playlists and str(playlists[0].get("playlistUrl") or "").startswith("https://"):
            link = {"stream": playlists[0]["playlistUrl"]}
        else:
            return None
        captions = {lang.normalize(c.get("id") if isinstance(c, dict) else c) for c in v.get("captionLanguages") or []} - {None}
        if captions:
            link["captions"] = url + "/captions"
        if best and public_https(best.get("fileUrl")):
            link["listen"] = best["fileUrl"]
        spoken = lang.normalize((v.get("language") or {}).get("id"))
        likes, dislikes = to_int(v.get("likes")), to_int(v.get("dislikes"))
        votes = likes + dislikes
        item = self.release(
            v["name"], "PeerTube: " + urlsplit(v["url"]).netloc, link, size=to_int(best and best.get("size")),
            audio={spoken} if spoken else (), subs=captions, direct=not best, rating=5 * likes / votes if votes else 0,
            votes=votes, popularity=to_int(v.get("views")), webseed=False, hosted=bool(best))
        return {**item, "quality": f"{height(best)}p" if best and height(best) else ""}

    async def captions(self, url):
        data = await self.get_json(url)
        host = "https://" + urlsplit(url).netloc
        return [{"link": {"url": c.get("fileUrl") or urljoin(host, c["captionPath"])},
                 "lang": lang.normalize((c.get("language") or {}).get("id")) or "", "name": "", "source": "PeerTube"}
                for c in data.get("data") or [] if c.get("fileUrl") or c.get("captionPath")]

    # ---------- EduPlay ----------
    async def eduplay(self, query):
        """Vídeos de universidades na plataforma da RNP. Só entram os que a instituição liberou para download."""
        data = await self.get_json(EDUPLAY + "videos", params={"term": query, "quantity": "50"})
        slots = asyncio.Semaphore(8)

        async def detail(v):
            try:
                async with slots:
                    url, limit = f"{EDUPLAY}videos/{int(v['id'])}", ClientTimeout(total=5)
                    d = await self.get_json(url, timeout=limit)
                    if d.get("downloadable") is not True or d.get("requiredAuthentication"):
                        return None
                    return self.eduplay_release(d, json.loads(await self.get(url + "/download-versions", timeout=limit)))
            except (SourceError, ClientError, TimeoutError, AttributeError, KeyError, TypeError, ValueError):
                return None
        # "external" são registros de outros portais, sem arquivo na EduPlay.
        found = [v for v in data.get("contents") or [] if not v.get("external")]
        return [r for r in await asyncio.gather(*(detail(v) for v in found)) if r]

    def eduplay_release(self, d, versions):
        height = lambda v: to_int(v.get("frameHeight"))  # noqa: E731
        files = [v for v in versions if public_https(v.get("url")) and v.get("fileFormat")]
        if not files:
            return None
        # O arquivo original costuma ser enorme; a versão convertida toca em qualquer aparelho.
        best = max(files, key=lambda v: (not v.get("isOriginal"), height(v) <= 1080, height(v)))
        captions = [{"link": {"url": s["filePath"]}, "lang": EDUPLAY_SUBS[name], "name": "", "source": "EduPlay"}
                    for name, s in ((d.get("mediaInfo") or {}).get("subtitles") or {}).items()
                    if name in EDUPLAY_SUBS and public_https(s.get("filePath"))]
        where = (d.get("institution") or {}).get("name")
        item = self.release(
            d["name"], "EduPlay" + (f": {where}" if where else ""),
            {"http": best["url"], "ext": "." + best["fileFormat"].lower(), "ref": f"{d['id']}/{best['id']}", "captions": captions},
            size=to_int(best.get("fileSize")), subs={c["lang"] for c in captions}, popularity=to_int(d.get("qtAccess")),
            hosted=True, kind="video")
        if not item["audio"] and not item.get("silent"):  # a plataforma não informa o idioma falado
            item |= {"audio": ["pt-BR"], "guess": True}
        return {**item, "quality": f"{height(best)}p" if height(best) else ""}

    async def eduplay_url(self, ref):
        """Os endereços do CDN expiram: pede um novo a cada tentativa."""
        video, version = ref.split("/")
        for v in json.loads(await self.get(f"{EDUPLAY}videos/{int(video)}/download-versions")):
            if str(v.get("id")) == version and public_https(v.get("url")):
                return v["url"]
        raise SourceError("o vídeo não está mais disponível para download")

    # ---------- podcasts ----------
    @staticmethod
    def feed_name(url):
        parts = urlsplit(url)
        return f"podcast {parts.netloc}{parts.path}"

    async def feed(self, url):
        until, items = self.feeds.get(url, (0, None))
        if time.monotonic() < until:
            return items
        try:
            root = ET.fromstring(await self.get(url, timeout=ClientTimeout(total=12)))
        except ET.ParseError:
            raise SourceError("o endereço não é um feed RSS") from None
        text = lambda node, tag: (node.findtext(tag) or "").strip()  # noqa: E731
        channel = root.find("channel")
        if channel is None:
            raise SourceError("o endereço não é um feed RSS")
        spoken, items = lang.normalize(text(channel, "language")), []
        for x in channel.iter("item"):
            enc = x.find("enclosure")
            link = enc.get("url", "") if enc is not None else ""
            ext = re.search(r"\.(mp3|m4a|ogg|opus|aac|flac|mp4|m4v)$", urlsplit(link).path, re.I)
            kind = (enc.get("type") or "") if enc is not None else ""
            ext = ext[0].lower() if ext else {"audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/x-m4a": ".m4a"}.get(kind)
            if not ext or not link.startswith(("http://", "https://")) or not text(x, "title"):
                continue
            try:
                date = parsedate_to_datetime(text(x, "pubDate")).strftime("%Y-%m-%d")
            except ValueError:
                date = ""
            items.append({
                "title": html.unescape(text(x, "title")), "show": html.unescape(text(channel, "title")), "date": date,
                "about": fold(html.unescape(re.sub(r"<[^>]*>", " ", text(x, "description")))),
                "link": {"http": link, "ext": ext}, "size": to_int(enc.get("length")), "lang": spoken})
        self.feeds[url] = (time.monotonic() + FEED_TTL, items)
        return items

    def episode(self, x):
        name = f"{x['date']} {x['title']}".strip()
        return self.release(name, x["show"], x["link"], size=x["size"] if x["size"] > 10_000 else 0,
                            audio={x["lang"]} if x["lang"] else (), hosted=True, kind="podcast", folder=x["show"])

    async def podcast(self, url, query):
        words = fold(query).split()
        hits = []
        for x in await self.feed(url):
            title = fold(x["title"] + " " + x["show"])
            if all(re.search(rf"\b{re.escape(w)}", title + " " + x["about"]) for w in words):
                hits.append((not all(w in title for w in words), x))
        return [self.episode(x) for _, x in sorted(hits, key=lambda h: h[0])[:20]]

    async def radios(self):
        async def latest(url):
            return (await self.feed(url))[:12]
        found, errors = await self.gather([(self.feed_name(u), latest(u)) for u in self.cfg["podcasts"]])
        unique = {x["link"]["http"]: x for x in found}
        return [self.episode(x) for x in sorted(unique.values(), key=lambda x: x["date"], reverse=True)], errors

    async def torrent(self, url):
        """Baixa um .torrent; indexadores podem redirecionar para um magnet."""
        for _ in range(6):
            if url.startswith("magnet:"):
                return url
            if not url.startswith(("http://", "https://")):
                raise SourceError("link de torrent inválido")
            async with self.http.get(url, allow_redirects=False) as r:
                if r.status in (301, 302, 303, 307, 308):
                    location = r.headers.get("Location", "")
                    url = location if location.startswith("magnet:") else urljoin(url, location)
                    continue
                if r.status != 200:
                    raise SourceError(f"torrent indisponível (HTTP {r.status})")
                return await read_limited(r)
        raise SourceError("redirecionamentos demais")
