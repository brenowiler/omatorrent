"""Servidor web: interface, API e pasta de mídia para o Kodi."""
import asyncio
import base64
import hmac
import mimetypes
import secrets
import shutil
from pathlib import Path
from urllib.parse import quote, urlsplit

import aiohttp
from aiohttp import web

from . import kodi, lang, share, tracks, trackers
from .collections import COLLECTIONS
from .config import Config
from .direct import Direct
from .engine import Engine, EngineError
from .sources import SourceError, Sources, read_limited

WEB = Path(__file__).parent / "web"
MIME = {".mkv": "video/x-matroska", ".ts": "video/mp2t", ".m2ts": "video/mp2t", ".srt": "text/plain",
        ".flac": "audio/flac", ".opus": "audio/ogg", ".avi": "video/x-msvideo", ".ogv": "video/ogg"}
# Sem dados: o sistema operacional busca estes arquivos sem senha ao instalar o app.
PUBLIC = ("/manifest.webmanifest", "/static/icon-192.png", "/static/icon-512.png", "/static/icon-maskable.png")
KINDS = ("all", "movie", "series", "audio")


class App:
    def __init__(self, cfg):
        self.cfg = cfg
        self.engine = Engine(cfg, self.auto_subtitles)
        self.direct = Direct(cfg, self.auto_subtitles)
        self.checking = asyncio.Semaphore(3)
        self.token = secrets.token_hex(16)  # só leitura de /media, para o ffprobe local

    # ---------- infraestrutura ----------
    @web.middleware
    async def guard(self, request, handler):
        if not kodi.trusted_host(request.host, self.cfg):
            return web.json_response({"error": "host não permitido; defina public_url"}, status=403)
        local = request.method == "GET" and request.path.startswith(("/media/", "/check/")) \
            and hmac.compare_digest(request.headers.get("X-Omat-Token", "").encode(), self.token.encode())
        if self.cfg.password and not local and request.path not in PUBLIC:
            given = request.headers.get("Authorization", "").removeprefix("Basic ")
            want = base64.b64encode(f"{self.cfg.user}:{self.cfg.password}".encode()).decode()
            if not hmac.compare_digest(given.encode(), want.encode()):
                return web.Response(status=401, headers={"WWW-Authenticate": 'Basic realm="omatorrent"'})
        # Exigir JSON força o preflight de CORS, que nunca é aceito: sites externos não enviam comandos.
        if request.method == "POST" and request.content_type != "application/json":
            return web.json_response({"error": "envie JSON"}, status=415)
        try:
            return await handler(request)
        except (EngineError, SourceError, RuntimeError) as e:
            return web.json_response({"error": str(e)}, status=400)
        except (KeyError, ValueError, TypeError, AttributeError) as e:
            return web.json_response({"error": f"pedido inválido ({type(e).__name__})"}, status=400)
        except (aiohttp.ClientError, TimeoutError) as e:
            return web.json_response({"error": f"falha de rede ({type(e).__name__})"}, status=502)

    async def lifespan(self, app):
        self.http = aiohttp.ClientSession(trust_env=True, timeout=aiohttp.ClientTimeout(total=25),
                                          headers={"User-Agent": "omatorrent"})
        self.sources = Sources(self.cfg, self.http)
        self.trackers = trackers.TrackerList(self.cfg, self.sources.get)
        self.trackers.load()
        updating = asyncio.create_task(self.trackers.run())
        self.engine.fetch = self.fetch_range
        self.engine.archive_hashes = self.sources.archive_hashes
        self.engine.stream_source = self.stream_source
        self.direct.http, self.direct.resolve = self.http, self.sources.eduplay_url
        self.direct.stream_source = self.stream_source
        self.engine.on_tracks = self.direct.on_tracks = self.learn
        await self.engine.start()
        await self.direct.start()
        yield
        updating.cancel()
        await self.direct.stop()
        await self.engine.stop()
        await self.http.close()

    def learn(self, t):
        found = tracks.verdict(t.meta["tracks"])
        if found and t.meta.get("item"):
            self.sources.verdicts.put(t.meta["item"], found)

    def stream_source(self, path):
        return self.local_source("/media/" + quote(str(path.relative_to(self.cfg.downloads))))

    def local_source(self, path):
        host = "127.0.0.1" if self.cfg.host in ("0.0.0.0", "::") else self.cfg.host
        host = f"[{host}]" if ":" in host else host
        return ["-headers", f"X-Omat-Token: {self.token}\r\n",
                f"http://{host}:{self.cfg.port}{path}"]

    async def fetch_range(self, url, start, size):
        async with self.http.get(url, headers={"Range": f"bytes={start}-{start + size - 1}"}) as r:
            data = await r.content.readexactly(size) if r.status == 206 else b""
        if len(data) != size:
            raise SourceError(f"trecho indisponível (HTTP {r.status})")
        return data

    def build(self):
        app = web.Application(middlewares=[self.guard], client_max_size=16 << 20)
        app.cleanup_ctx.append(self.lifespan)
        r = app.router
        r.add_get("/", lambda _: web.FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"}))
        r.add_static("/static", WEB)
        # O service worker precisa ficar na raiz para cobrir o app inteiro.
        r.add_get("/sw.js", lambda _: web.FileResponse(WEB / "sw.js", headers={
            "Cache-Control": "no-cache", "Content-Type": "text/javascript"}))
        r.add_get("/manifest.webmanifest", lambda _: web.FileResponse(WEB / "manifest.webmanifest", headers={
            "Cache-Control": "no-cache", "Content-Type": "application/manifest+json"}))
        r.add_get("/api/state", self.state)
        r.add_get("/api/settings", self.settings)
        r.add_post("/api/settings", self.save_settings)
        r.add_post("/api/addons", self.addons)
        r.add_post("/api/torznab", self.torznab)
        r.add_get("/api/search", self.search)
        r.add_post("/api/check", self.check)
        r.add_post("/api/alive", self.alive)
        r.add_get("/check/{key}", self.check_file)
        r.add_get("/api/sources/test", self.test_source)
        r.add_get("/api/sources/export", self.export)
        r.add_post("/api/sources/import", self.import_)
        r.add_get("/api/collection/{name}", self.collection)
        r.add_get("/api/meta", self.meta)
        r.add_get("/api/streams", self.streams)
        r.add_get("/api/subtitles", self.subtitles)
        r.add_post("/api/torrents", self.add)
        r.add_post("/api/torrents/{key}/{action}", self.action)
        r.add_post("/api/kodi/{action}", self.kodi)
        r.add_get("/media", self.media)
        r.add_get("/media/{path:.*}", self.media)
        return app

    # ---------- busca ----------
    @staticmethod
    def kind(request):
        kind = request.query.get("type", "all")
        if kind not in KINDS:
            raise ValueError
        return kind

    async def search(self, request):
        q, kind = request.query["q"].strip(), self.kind(request)
        if not q:
            raise ValueError

        async def titles():
            return ([], []) if kind == "audio" else await self.sources.titles(q, kind)
        (t, e1), (r, e2) = await asyncio.gather(titles(), self.sources.releases(
            q, kind, request.query.get("audio", ""), request.query.get("subs", "")))
        return web.json_response({"titles": t, "releases": r, "errors": e1 + e2})

    async def collection(self, request):
        name = request.match_info["name"]
        items, errors = await self.sources.radios() if name == "radios" else (await self.sources.collection(name), [])
        return web.json_response({"titles": [], "releases": items, "errors": errors})

    async def meta(self, request):
        return web.json_response(await self.sources.meta(self.kind(request), request.query["id"]))

    async def streams(self, request):
        q = request.query
        items, errors = await self.sources.streams(
            self.kind(request), q["id"], q["name"], q.get("year", ""), q.get("season"), q.get("episode"),
            q.get("audio", ""), q.get("subs", ""), q.get("typed", ""))
        return web.json_response({"releases": items, "errors": errors})

    async def subtitles(self, request):
        items, errors = await self.sources.subtitles(self.kind(request), request.query["id"])
        return web.json_response({"subs": [self.sources.remember(x) for x in items], "errors": errors})

    # ---------- verificação ----------
    async def alive(self, request):
        """Quais resultados ainda têm quem envie ou servidor que responda."""
        ids = [str(i) for i in (await request.json())["ids"]][:300]
        items = {i: self.sources.items[i] for i in ids if i in self.sources.items}
        found = await trackers.alive(items, self.http, self.cfg.announce())
        for i, x in found.items():
            if x.get("seeds") is not None:
                items[i]["seeds"] = x["seeds"]
        return web.json_response(found)

    async def check(self, request):
        """Descobre o idioma do áudio de um resultado antes de baixar."""
        job = asyncio.ensure_future(self.identify(await request.json()))
        try:
            while not job.done():  # nova busca: o navegador desiste, e não faz sentido seguir baixando
                if request.transport is None or request.transport.is_closing():
                    raise EngineError("cancelado")
                await asyncio.wait([job], timeout=0.5)
            return web.json_response(job.result())
        finally:
            job.cancel()

    async def identify(self, body):
        item, auto = self.sources.items.get(body["id"]), body.get("auto") is True
        if not item:
            raise EngineError("resultado expirou; refaça a busca")
        if not shutil.which("ffprobe"):
            raise EngineError("instale o ffmpeg para verificar o idioma")
        link, found = item["link"], []
        # Em lote, a etiqueta basta para poupar banda, a menos que o nome diga outra coisa.
        trust, limit = auto and not item["guess"], 45 if auto else 120
        async with self.checking:
            url = await self.sources.listen_url(link)
            if url:
                try:
                    async with asyncio.timeout(limit):
                        found = await tracks.examine([url], self.cfg.dir / "modelos", trust)
                except TimeoutError:
                    raise EngineError("o servidor demorou demais para enviar o áudio") from None
            else:
                source = await self.torrent_source(link)
                found = await self.engine.check(source, {"file": link.get("file"), **dict(zip(("season", "episode"), link.get("episode") or ()))},
                                                lambda key: self.local_source(f"/check/{key}"), trust, limit)
        if not any(t["type"] == "audio" for t in found):
            raise EngineError("não consegui ler o áudio deste arquivo")
        known = tracks.verdict(found)
        if not known:
            raise EngineError("não deu para reconhecer o idioma: pouca fala ou confiança baixa" if tracks.can_listen() else
                              "o arquivo não informa o idioma; rode ./install.sh para ativar o reconhecimento da fala")
        self.sources.verdicts.put(tracks.identity(link), known)
        item |= self.sources.checked(known)
        return {k: item[k] for k in ("audio", "silent", "guess", "multi", "checked")}

    async def check_file(self, request):
        t = self.engine.checks.get(request.match_info["key"])
        if not t or not t.main:
            raise web.HTTPNotFound
        index, path, size = t.main
        return await self.stream(request, path, t, index, size)

    async def torrent_source(self, link):
        if "hash" in link:
            return f"magnet:?xt=urn:btih:{link['hash']}" + "".join("&tr=" + quote(x, safe="") for x in link["trackers"])
        return await self.sources.torrent(link["url"])

    async def test_source(self, request):
        q = request.query
        return web.json_response(await self.sources.test(q["source"], q.get("q", "").strip() or "brasil"))

    async def export(self, _):
        data, skipped = share.export(self.cfg)
        return web.json_response({"text": share.dump(data), "skipped": skipped})

    async def import_(self, request):
        self.cfg.update(**share.merge(self.cfg, await request.json()))
        return await self.settings(request)

    # ---------- torrents ----------
    def owner(self, key):
        return self.direct if key in self.direct.torrents else self.engine

    async def state(self, _):
        torrents = [e.snapshot(t) for e in (self.engine, self.direct) for t in e.torrents.values()]
        disk = shutil.disk_usage(self.cfg.downloads)
        return web.json_response({"torrents": sorted(torrents, key=lambda t: -t["added"]),
                                  "down": sum(t["down"] for t in torrents), "up": sum(t["up"] for t in torrents),
                                  "free": disk.free})

    async def add(self, request):
        body = await request.json()
        ctx = body.get("media") or {}
        meta = {"title": str(ctx.get("title") or ""), "year": str(ctx.get("year") or "")[:4],
                "media_id": str(ctx.get("id") or ""), "kind": ctx.get("type") if ctx.get("type") in KINDS[1:] else "",
                "season": int(ctx.get("season") or 0), "episode": int(ctx.get("episode") or 0)}
        if body.get("id"):
            item = self.sources.items.get(body["id"])
            if not item:
                raise EngineError("resultado expirou; refaça a busca")
            link = item["link"]
            if "stream" in link:
                raise EngineError("este resultado é um link direto: use Reproduzir no Kodi")
            meta |= {"name": item["name"], "file": link.get("file"), "webseed": item.get("webseed", False),
                     "captions": link.get("captions", ""), "item": tracks.identity(link)}
            meta["kind"] = meta["kind"] or item.get("kind", "")
            if "http" in link:
                t = self.direct.add(link, {**meta, "folder": item.get("folder", "")})
                return web.json_response({"key": t.key})
            source = await self.torrent_source(link)
        elif body.get("torrent"):
            source = base64.b64decode(body["torrent"], validate=True)
        else:
            source = str(body["magnet"]).strip()
            if not source.startswith("magnet:"):
                meta["webseed"] = urlsplit(source).hostname == "archive.org"
                source = await self.sources.torrent(source)
        t = self.engine.add(source, meta)
        return web.json_response({"key": t.key})

    async def action(self, request):
        key, action = request.match_info["key"], request.match_info["action"]
        body = await request.json()
        engine = self.owner(key)
        t = engine.find(key)
        if action == "pause":
            engine.pause(key)
        elif action == "resume":
            engine.resume(key)
        elif action == "remove":
            engine.remove(key, files=body.get("files") is True)
        elif action == "files":
            engine.select(key, {int(i) for i in body["wanted"]})
        elif action == "subtitle":
            await self.fetch_subtitle(t, self.sources.items[body["id"]])
        else:
            raise web.HTTPNotFound
        return web.json_response({"ok": True})

    async def fetch_subtitle(self, t, item):
        async with self.http.get(item["link"]["url"]) as r:
            if r.status != 200:
                raise SourceError(f"legenda indisponível (HTTP {r.status})")
            return self.owner(t.key).save_subtitle(t, item["lang"], await read_limited(r))

    async def auto_subtitles(self, t):
        """Assim que os arquivos são conhecidos, baixa as legendas preferidas."""
        m = t.meta
        if m["subs"]:
            return
        if m.get("captions"):
            found = m["captions"] if isinstance(m["captions"], list) else await self.sources.captions(m["captions"])
            for s in found:  # o PeerTube não separa Brasil de Portugal
                if s["lang"] == "pt" and "pt-BR" in self.cfg["sub_langs"]:
                    s["lang"] = "pt-BR"
        elif m.get("media_id") and m.get("kind") in ("movie", "series"):
            found, _ = await self.sources.subtitles(m["kind"], m["media_id"])
        else:
            return
        name = set(m["name"].lower().replace(".", " ").split())
        for code in self.cfg["sub_langs"]:
            # Prefere a legenda cujo release mais se parece com o torrent escolhido.
            options = sorted((s for s in found if s["lang"] == code), reverse=True, key=lambda s: len(
                name & set(s["name"].lower().replace(".", " ").split())))
            for s in options[:3]:
                try:
                    await self.fetch_subtitle(t, s)
                    break
                except (SourceError, EngineError, aiohttp.ClientError, TimeoutError) as e:
                    print(f"legenda {code} falhou: {type(e).__name__}")

    # ---------- configuração ----------
    async def settings(self, _):
        addons = [{"n": i, "host": urlsplit(url).hostname, "name": (m or {}).get("name") or urlsplit(url).hostname,
                   "description": (m or {}).get("description") or "", "error": err or "",
                   "resources": sorted({x if isinstance(x, str) else x.get("name", "") for x in (m or {}).get("resources", [])})}
                  for i, (url, m, err) in enumerate(await self.sources.addons())]
        c = self.cfg
        return web.json_response({
            **{k: c[k] for k in ("theme", "audio", "subs", "sub_langs", "archive", "peertube", "eduplay", "auto_check", "podcasts", "down_kib", "up_kib", "ratio",
                                 "public_url", "trackers", "tracker_list")},
            "listed": {"count": len(c.listed), "updated": self.trackers.updated(), "error": self.trackers.error},
            "collections": [{"id": k, "name": v[0], "about": v[1]} for k, v in COLLECTIONS.items()] + [
                {"id": "radios", "name": "Rádios públicas e podcasts", "about": "Episódios recentes de Rádio Senado, Rádio USP, Podcast Unesp e dos que você adicionar"}],
            "testable": [{"key": k, "name": v} for k, v in self.sources.testable()], "listen": tracks.can_listen(), "probe": bool(shutil.which("ffprobe")),
            "addons": addons, "languages": lang.NAMES,
            "torznab": [{"n": i, "name": t["name"], "keyless": not t["key"], "host": urlsplit(t["url"]).netloc} for i, t in enumerate(c["torznab"])],
            "kodi": {"url": c["kodi"]["url"], "user": c["kodi"]["user"], "has_password": bool(c["kodi"]["password"])},
            "media_url": kodi.base_url(c) + "/media/", "downloads": str(c.downloads),
            "protected": bool(c.password), "auth_user": c.user if c.password else ""})

    async def save_settings(self, request):
        b, new = await request.json(), {}
        for k in ("audio", "subs"):
            if k in b and (b[k] in lang.NAMES or b[k] == ""):
                new[k] = b[k]
        if "sub_langs" in b:
            new["sub_langs"] = [x for x in lang.NAMES if x in b["sub_langs"]]
        if "theme" in b:
            new["theme"] = str(b["theme"])[:40]
        for k in ("archive", "peertube", "eduplay"):
            if k in b:
                new[k] = bool(b[k])
        if b.get("auto_check") in ("all", "direct", "off"):
            new["auto_check"] = b["auto_check"]
        if b.get("tracker_list") in ("best", "all", "off"):
            new["tracker_list"] = b["tracker_list"]
        for k in ("down_kib", "up_kib"):
            if k in b:
                new[k] = min(max(0, int(b[k])), 2_000_000)
        if "ratio" in b:
            new["ratio"] = max(0.0, float(b["ratio"]))
        if "trackers" in b:
            new["trackers"] = [x.strip() for x in b["trackers"] if x.strip().startswith(("udp://", "http://", "https://"))][:100]
        if "podcasts" in b:
            urls = [x.strip() for x in b["podcasts"] if x.strip().startswith(("http://", "https://"))]
            new["podcasts"] = list(dict.fromkeys(urls))[:60]
        if "public_url" in b:
            new["public_url"] = self.http_url(b["public_url"], empty=True)
        if "kodi" in b:
            k = b["kodi"]
            new["kodi"] = {"url": self.http_url(k["url"], empty=True), "user": str(k.get("user") or ""),
                           "password": str(k["password"]) if k.get("password") else self.cfg["kodi"]["password"]}
        self.cfg.update(**new)
        if "tracker_list" in new:
            await self.trackers.refresh()
        self.engine.apply_limits()
        return await self.settings(request)

    @staticmethod
    def http_url(value, empty=False):
        value = str(value).strip().rstrip("/")
        if empty and not value:
            return ""
        if "://" not in value:
            value = "http://" + value
        if urlsplit(value).scheme not in ("http", "https") or not urlsplit(value).hostname:
            raise SourceError("endereço inválido")
        return value

    async def addons(self, request):
        b, urls = await request.json(), list(self.cfg["addons"])
        if "remove" in b:
            del urls[int(b["remove"])]
        else:
            url = self.sources.manifest_url(str(b["url"]))
            await self.sources.manifest(url)  # só entra se responder com um manifesto válido
            if url not in urls:
                urls.append(url)
        self.cfg.update(addons=urls)
        return await self.settings(request)

    async def torznab(self, request):
        b, items = await request.json(), list(self.cfg["torznab"])
        if "remove" in b:
            del items[int(b["remove"])]
        else:
            t = {"url": self.http_url(b["url"]), "key": str(b.get("key") or "").strip()}
            t["name"] = str(b.get("name") or urlsplit(t["url"]).hostname)[:60]
            await self.sources.torznab(t, "test", "all")  # valida endereço e chave antes de salvar
            items.append(t)
        self.cfg.update(torznab=items)
        return await self.settings(request)

    # ---------- Kodi ----------
    async def kodi(self, request):
        action, b = request.match_info["action"], await request.json()
        if action == "test":
            r = await kodi.rpc(self.cfg, self.http, "Application.GetProperties", {"properties": ["name", "version"]})
            ip = urlsplit(kodi.base_url(self.cfg)).hostname or ""
            net = ip.rpartition(".")[0] + ".0/24" if ip.count(".") == 3 else "192.168.0.0/16"
            return web.json_response({"name": r["name"], "version": f"{r['version']['major']}.{r['version']['minor']}",
                                      "reach": await kodi.reaches(self.cfg, self.http),
                                      "firewall": f"sudo ufw allow from {net} to any port {self.cfg.port} proto tcp"})
        if action == "find":
            net = kodi.home_network(kodi.local_ip())
            return web.json_response({"network": str(net), "found": await kodi.find([str(h) for h in net.hosts()])})
        if action == "shortcut":
            return web.json_response({"added": await kodi.shortcut(self.cfg, self.http)})
        if action == "scan":
            await kodi.rpc(self.cfg, self.http, "VideoLibrary.Scan")
        elif action == "play":
            if b.get("id"):
                url = self.sources.items[b["id"]]["link"]["stream"]
            else:
                engine = self.owner(b["key"])
                t = engine.find(b["key"])
                files = {i: p for i, p, *_ in t.files()}
                main = engine.main_file(t)
                path = files[int(b["file"])] if b.get("file") is not None else main and main[1]
                if not path:
                    raise EngineError("ainda não há arquivo de mídia para tocar")
                url = kodi.base_url(self.cfg, True) + "/media/" + quote(str(path.relative_to(self.cfg.downloads)))
            await kodi.rpc(self.cfg, self.http, "Player.Open", {"item": {"file": url}})
        else:
            raise web.HTTPNotFound
        return web.json_response({"ok": True})

    async def media(self, request):
        root, raw = self.cfg.downloads, request.match_info.get("path", "")
        if "\0" in raw:
            raise web.HTTPNotFound
        path = (root / raw.strip("/")).resolve()
        if path != root and root not in path.parents:
            raise web.HTTPNotFound
        if any(p.startswith(".") for p in path.relative_to(root).parts) or path.name.endswith(kodi.HIDDEN):
            raise web.HTTPNotFound
        pending = self.engine.pending() | self.direct.pending()
        if path in pending:
            return await self.stream(request, path, *pending[path])
        if path.is_file():
            return web.FileResponse(path, headers={"Content-Type": self.mime(path)})
        if not (path.is_dir() or any(path in p.parents for p in pending)):
            raise web.HTTPNotFound
        if not request.path.endswith("/"):
            raise web.HTTPFound(request.rel_url.raw_path + "/")
        return web.Response(text=kodi.render(path, root, kodi.listing(path, root, pending)), content_type="text/html")

    @staticmethod
    def mime(path):
        # Só tipos de mídia: um .html vindo de torrent jamais roda na origem da interface.
        kind = MIME.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or ""
        return kind if kind.startswith(("video/", "audio/", "text/plain")) or kind in ("image/jpeg", "image/png") \
            else "application/octet-stream"

    async def stream(self, request, path, t, index, size):
        try:
            rng = request.http_range
        except ValueError:
            raise web.HTTPRequestRangeNotSatisfiable from None
        start = rng.start or 0
        start = max(0, size + start) if start < 0 else start
        end = min(size, rng.stop if rng.stop is not None else size)
        if start >= end and size:
            return web.Response(status=416, headers={"Content-Range": f"bytes */{size}"})
        partial = "Range" in request.headers
        resp = web.StreamResponse(status=206 if partial else 200, headers={
            "Accept-Ranges": "bytes", "Content-Type": self.mime(path)})
        if partial:
            resp.headers["Content-Range"] = f"bytes {start}-{end - 1}/{size}"
        resp.content_length = end - start
        await resp.prepare(request)
        if request.method == "HEAD":
            return resp
        try:
            async for chunk in self.owner(t.key).read(t, index, start, end):
                await resp.write(chunk)
        except (EngineError, TimeoutError, ConnectionError):
            # Cabeçalho já enviado: derruba a conexão para o player tentar de novo.
            if request.transport:
                request.transport.abort()
        return resp


def main():
    cfg = Config()
    print(f"omatorrent  interface: http://localhost:{cfg.port}  |  Kodi: {kodi.base_url(cfg)}/media/")
    if not cfg.password:
        print("aviso: sem senha; qualquer aparelho da rede pode controlar. Defina OMAT_PASSWORD para proteger.")
    web.run_app(App(cfg).build(), host=cfg.host, port=cfg.port, print=None, access_log=None, shutdown_timeout=3)
