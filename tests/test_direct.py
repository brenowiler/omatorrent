"""Downloads HTTP: retomada, troca de arquivo, expiração do link e leitura antes do fim."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

from omatorrent import direct
from omatorrent.config import DEFAULTS, Config
from omatorrent.direct import Direct
from omatorrent.engine import EngineError
from omatorrent.sources import Sources

RSS = """<rss xmlns:itunes="x"><channel><title>Autores &amp; Livros</title><language>pt-BR</language>
<item><title>Machado de Assis</title><pubDate>Wed, 23 Dec 2026 06:00:00 -0300</pubDate>
<description>&lt;p&gt;Um conto&lt;/p&gt;</description><enclosure url="%s/ep.mp3" length="500000" type="audio/mpeg"/></item>
<item><title>Sem áudio</title></item></channel></rss>"""


class Http(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data, self.etag, self.seen, self.cut = os.urandom(500_000), '"a"', [], 0
        app = web.Application()
        app.router.add_get("/ep.mp3", self.serve)
        app.router.add_get("/page.mp3", lambda r: self.text("<html>", "text/html"))
        app.router.add_get("/rss", lambda r: self.text(RSS % self.base, "text/xml"))
        self.web = TestServer(app)
        await self.web.start_server()
        self.base = f"http://127.0.0.1:{self.web.port}"
        self.http = aiohttp.ClientSession()
        self.sleep, direct.RETRIES = asyncio.sleep, 3
        await self.launch()

    async def launch(self):
        base = Path(self.tmp.name)
        self.cfg = Config({"OMAT_CONFIG_DIR": str(base / "cfg"), "OMAT_DOWNLOADS": str(base / "dl")})
        self.direct = Direct(self.cfg)
        self.direct.http = self.http
        await self.direct.start()

    @staticmethod
    async def text(body, kind):
        return web.Response(text=body, content_type=kind)

    async def serve(self, request):
        """`cut`: derruba a conexão depois de tantos bytes, uma vez."""
        self.seen.append(request.headers.get("Range"))
        rng, data = request.http_range, self.data
        fresh = request.headers.get("If-Range") not in (None, self.etag)
        start = 0 if fresh else rng.start or 0
        end = len(data) if fresh or rng.stop is None else rng.stop
        partial = "Range" in request.headers and not fresh
        r = web.StreamResponse(status=206 if partial else 200, headers={"ETag": self.etag, "Content-Type": "audio/mpeg"})
        if partial:
            r.headers["Content-Range"] = f"bytes {start}-{end - 1}/{len(data)}"
        r.content_length = end - start
        await r.prepare(request)
        if self.cut:
            stop, self.cut = self.cut, 0
            await r.write(data[start:start + stop])
            await asyncio.sleep(0.2)
            request.transport.abort()
            return r
        await r.write(data[start:end])
        return r

    async def asyncTearDown(self):
        await self.direct.stop()
        await self.http.close()
        await self.web.close()
        self.tmp.cleanup()

    def add(self, path="/ep.mp3", **link):
        return self.direct.add({"http": self.base + path, "ext": ".mp3", **link}, {"name": "Ep: 1/2", "kind": "podcast", "folder": "Show"})

    async def until(self, t, state):
        for _ in range(150):
            if self.direct.snapshot(t)["state"] == state:
                return
            await asyncio.sleep(0.05)
        self.fail(self.direct.snapshot(t))

    async def test_dropped_connection_resumes(self):
        self.cut = 200_000
        t = self.add()
        await self.until(t, "concluído")
        self.assertEqual(self.seen, [None, "bytes=200000-"])
        self.assertEqual(t.path.read_bytes(), self.data)
        self.assertEqual(t.path.relative_to(self.cfg.downloads), Path("Podcasts/Show/Ep 1 2.mp3"))
        self.assertFalse(t.part.exists())
        self.assertIs(self.add(), t)  # repetir não baixa de novo

    async def test_pause_restart_and_changed_file(self):
        self.cut = 200_000
        t = self.add()
        while t.done < 200_000:
            await asyncio.sleep(0.01)
        # O trecho que falta vem da origem; o player não precisa esperar.
        got = b"".join([c async for c in self.direct.read(t, 0, 199_000, 300_000)])
        self.assertEqual(got, self.data[199_000:300_000])
        self.direct.pause(t.key)
        await self.direct.stop()
        self.data, self.etag = os.urandom(400_000), '"b"'
        await self.launch()
        t = self.direct.torrents[t.key]
        self.assertEqual((self.direct.snapshot(t)["state"], t.done), ("pausado", 200_000))
        self.direct.resume(t.key)
        await self.until(t, "concluído")
        self.assertEqual(t.path.read_bytes(), self.data)  # nunca mistura as duas versões
        self.direct.remove(t.key, files=True)
        self.assertEqual((t.path.exists(), list(self.direct.state.iterdir())), (False, []))

    async def test_expired_link_is_renewed(self):
        async def resolve(ref):
            self.assertEqual(ref, "7/8")
            return self.base + "/ep.mp3"
        self.direct.resolve = resolve
        await self.until(self.add("/velho.mp3", ref="7/8"), "concluído")

    async def test_page_is_not_media(self):
        t = self.add("/page.mp3")
        await self.until(t, "erro")
        self.assertIn("página", t.error)
        self.assertFalse(t.path.exists())
        with self.assertRaises(EngineError):
            self.add("/x", ext=".exe")

    async def test_podcast_feed(self):
        sources = Sources({**DEFAULTS, "podcasts": [self.base + "/rss"]}, self.http)
        found, = await sources.podcast(self.base + "/rss", "machado contó")
        self.assertEqual((found["name"], found["source"], found["audio"]), ("2026-12-23 Machado de Assis", "Autores & Livros", ["pt-BR"]))
        self.assertEqual(sources.items[found["id"]]["link"], {"http": self.base + "/ep.mp3", "ext": ".mp3"})
        self.assertEqual(await sources.podcast(self.base + "/rss", "alencar"), [])
        items, errors = await sources.radios()
        self.assertEqual((len(items), errors), (1, []))
