"""Fluxo completo sem internet: addon, Torznab, web seed e legenda são servidos localmente."""
import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from urllib.parse import unquote

import libtorrent as lt
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from omatorrent.config import Config
from omatorrent.server import App

SRT = "1\n00:00:01,000 --> 00:00:02,000\nOlá, ação\n"


class Flow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.video = os.urandom(1_500_000)
        (base / "seed").mkdir()
        (base / "seed/Show.S01E02.1080p.mkv").write_bytes(self.video)
        self.slow = asyncio.Event()  # segura o seed para testar leitura durante o download

        fake = web.Application()

        async def seed(request):
            await self.slow.wait()
            return web.FileResponse(base / "seed/Show.S01E02.1080p.mkv")
        manifest = {"id": "t", "name": "Falso", "types": ["series"], "idPrefixes": ["tt"], "resources": ["stream", "subtitles"]}
        fake.router.add_get("/a/manifest.json", lambda r: self.js(manifest))
        fake.router.add_get("/a/stream/series/{id}", lambda r: self.js({"streams": [
            {"infoHash": "a" * 40, "fileIdx": 3, "title": "Show S01E02 1080p Dublado\n👤 7 💾 1.5 GB", "sources": ["tracker:udp://x:1/announce"]}]}))
        fake.router.add_get("/a/subtitles/series/{id}", lambda r: self.js({"subtitles": [
            {"id": "1", "lang": "pob", "url": f"{self.base}/sub.srt"}, {"id": "2", "lang": "eng", "url": f"{self.base}/no.srt"}]}))
        fake.router.add_get("/sub.srt", lambda r: self.text(SRT.encode("cp1252")))
        fake.router.add_get("/seed", seed)
        fake.router.add_get("/file.torrent", lambda r: self.text(self.torrent))

        async def torznab(r):
            if r.query["apikey"] != "segredo":
                return web.Response(text='<error code="100" description="Invalid API Key"/>')
            return web.Response(text=f'''<rss xmlns:torznab="http://torznab.com/schemas/2015/feed"><channel><item>
              <title>Show S01E02 1080p Legendado</title><size>1500000</size><link>{self.base}/file.torrent?apikey=segredo</link>
              <torznab:attr name="seeders" value="42"/></item></channel></rss>''')
        fake.router.add_get("/torznab", torznab)
        self.fake = TestServer(fake)
        await self.fake.start_server()
        self.base = f"http://127.0.0.1:{self.fake.port}"

        fs = lt.file_storage()
        lt.add_files(fs, str(base / "seed/Show.S01E02.1080p.mkv"))
        c = lt.create_torrent(fs, 16384 * 4)
        lt.set_piece_hashes(c, str(base / "seed"))
        c.add_url_seed(self.base + "/seed")
        self.torrent = lt.bencode(c.generate())

        self.env = {"OMAT_CONFIG_DIR": str(base / "cfg"), "OMAT_DOWNLOADS": str(base / "dl"), "OMAT_BT_PORT": "16881"}
        cfg = Config(self.env)
        cfg.update(tracker_list="off", archive=False, peertube=False, eduplay=False, podcasts=[], addons=[self.base + "/a/manifest.json"], trackers=[], torznab=[])
        await self.launch(cfg)

    async def launch(self, cfg):
        self.app = App(cfg)
        self.client = TestClient(TestServer(self.app.build()))
        await self.client.start_server()

    @staticmethod
    async def js(data):
        return web.json_response(data)

    @staticmethod
    async def text(data):
        return web.Response(body=data)

    async def asyncTearDown(self):
        self.slow.set()
        await self.client.close()
        await self.fake.close()
        self.tmp.cleanup()

    async def post(self, path, body, status=200):
        r = await self.client.post("/api/" + path, json=body)
        data = await r.json()
        self.assertEqual(r.status, status, data)
        return data

    async def get(self, path):
        r = await self.client.get("/api/" + path)
        self.assertEqual(r.status, 200, await r.text())
        return await r.json()

    async def until(self, check):
        for _ in range(150):
            t = (await self.get("state"))["torrents"][0]
            if check(t):
                return t
            await asyncio.sleep(0.1)
        self.fail(f"tempo esgotado: {t}")

    async def test_flow(self):
        bad = await self.post("torznab", {"url": self.base + "/torznab", "key": "errada"}, 400)
        self.assertIn("Invalid API Key", bad["error"])
        await self.post("torznab", {"name": "Jk", "url": self.base + "/torznab", "key": "segredo"})
        found = await self.get("streams?type=series&id=tt1:1:2&name=Show&season=1&episode=2")
        self.assertEqual(found["errors"], [])
        self.assertNotIn("segredo", json.dumps(found) + json.dumps(await self.get("settings")))
        addon, indexer = found["releases"]
        self.assertEqual((addon["audio"], addon["seeds"], addon["source"]), (["pt-BR"], 7, "Falso"))
        self.assertEqual((indexer["subs"], indexer["seeds"], indexer["source"]), (["pt-BR"], 42, "Jk"))

        media = {"type": "series", "title": "Show", "year": "2020", "id": "tt1:1:2", "season": 1, "episode": 2}
        key = (await self.post("torrents", {"id": indexer["id"], "media": media}))["key"]
        t = await self.until(lambda t: t["subs"])
        self.assertEqual(t["subs"], [{"lang": "pt-BR", "name": "Show.S01E02.1080p.pob.srt"}])

        # Listagem e leitura parcial funcionam antes de o arquivo existir por inteiro.
        listing = await (await self.client.get("/media/Series/Show%20%282020%29/")).text()
        self.assertIn('<a href="Show.S01E02.1080p.mkv">', listing)
        url = "/media/Series/Show%20%282020%29/Show.S01E02.1080p.mkv"
        asyncio.get_running_loop().call_later(0.5, self.slow.set)
        r = await self.client.get(url, headers={"Range": "bytes=1000000-1100000"})
        self.assertEqual((r.status, r.headers["Content-Range"]), (206, "bytes 1000000-1100000/1500000"))
        self.assertEqual(await r.read(), self.video[1000000:1100001])
        r = await self.client.get(url, headers={"Range": "bytes=9999999-"})
        self.assertEqual(r.status, 416)

        await self.until(lambda t: t["state"] == "semeando")
        self.assertEqual(await (await self.client.get(url)).read(), self.video)
        srt = await self.client.get("/media/Series/Show%20%282020%29/Show.S01E02.1080p.pob.srt")
        self.assertEqual((await srt.read()).decode("utf-8"), SRT)

        # Reinício: o download volta completo.
        await self.client.close()
        await self.launch(Config(self.env))
        await self.until(lambda t: t["state"] == "semeando" and t["progress"] == 1)
        await self.post(f"torrents/{key}/remove", {"files": True})
        await asyncio.sleep(2.5)
        self.assertEqual([p.name for p in self.app.cfg.downloads.rglob("*")], ["Series"])

    async def test_archive_item_with_rewritten_neighbour(self):
        """Vizinho alterado após o torrent: o vídeo é concluído e conferido pelo MD5."""
        folder = Path(self.tmp.name) / "ia/item"
        folder.mkdir(parents=True)
        data = {"v.mp4": os.urandom(100_000), "meta.xml": b"x" * 9_000}
        for name, content in data.items():
            (folder / name).write_bytes(content)
        fs = lt.file_storage()
        for name, content in data.items():
            fs.add_file("item/" + name, len(content))
        c = lt.create_torrent(fs, 65536, flags=lt.create_torrent.v1_only)
        lt.set_piece_hashes(c, str(folder.parent))
        data["meta.xml"] = b"y" * 9_000

        async def fetch(url, start, size):
            return data[url.rsplit("/", 1)[1]][start:start + size]

        async def hashes(item):
            return {"v.mp4": hashlib.md5(data["v.mp4"]).hexdigest()}
        engine = self.app.engine
        engine.fetch, engine.archive_hashes = fetch, hashes
        t = engine.add(lt.bencode(c.generate()), {"webseed": True, "kind": "movie"})
        while "checking" in str(t.handle.status().state):
            await asyncio.sleep(0.05)
        t.handle.add_piece(0, data["v.mp4"][:65536], 0)
        done = await self.until(lambda x: x["state"] == "semeando")
        self.assertEqual(done["progress"], 1)
        served = await self.client.get("/media/Filmes/item/v.mp4")
        self.assertEqual(await served.read(), data["v.mp4"])

    async def test_pieces_shared_by_two_files(self):
        """Peças de fronteira do Internet Archive chegam por HTTP e passam pelo hash."""
        folder = Path(self.tmp.name) / "ia/item"
        folder.mkdir(parents=True)
        data = {n: os.urandom(size) for n, size in (("a b.mp4", 100_000), ("b.jpg", 9_000), ("c.xml", 70_000))}
        for name, content in data.items():
            (folder / name).write_bytes(content)
        fs = lt.file_storage()
        for name, content in data.items():  # ordem fixa: o vídeo divide a última peça com b.jpg
            fs.add_file("item/" + name, len(content))
        c = lt.create_torrent(fs, 65536, flags=lt.create_torrent.v1_only)
        lt.set_piece_hashes(c, str(folder.parent))
        asked = []

        async def fetch(url, start, size):
            asked.append(url)
            return data[unquote(url.rsplit("/", 1)[1])][start:start + size]
        self.app.engine.fetch = fetch
        t = self.app.engine.add(lt.bencode(c.generate()), {"webseed": True, "kind": "movie"})
        index = 0
        edge = t.info.map_file(index, 99_999, 1).piece
        for _ in range(100):
            if t.handle.have_piece(edge):
                break
            await asyncio.sleep(0.1)
        self.assertTrue(t.handle.have_piece(edge))
        self.assertIn("https://archive.org/download/item/a%20b.mp4", asked)
        start = t.info.piece_length() * edge
        got = b"".join([x async for x in self.app.engine.read(t, index, start, 100_000)])
        self.assertEqual(got, data["a b.mp4"][start:])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "precisa do ffmpeg")
    async def test_tracks_are_read_before_the_download_ends(self):
        folder = Path(self.tmp.name)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=60", "-f", "lavfi", "-i", "sine=d=60",
                        "-map", "0", "-map", "1", "-c:a", "pcm_s16le", "-metadata:s:a:0", "language=por",
                        "-metadata:s:a:0", "title=Português (Brasil)", "-metadata:s:a:1", "language=eng",
                        str(folder / "v.mkv")], check=True)
        content = (folder / "v.mkv").read_bytes()
        fs = lt.file_storage()
        fs.add_file("v.mkv", len(content))
        c = lt.create_torrent(fs, 65536, flags=lt.create_torrent.v1_only)
        lt.set_piece_hashes(c, str(folder))
        self.app.cfg.port = self.client.port
        self.app.cfg.password = "secreta"  # o ffprobe local lê /media sem conhecer a senha
        t = self.app.engine.add(lt.bencode(c.generate()), {})
        self.assertEqual(t.meta["name"], "v.mkv")
        pieces = t.info.num_pieces()
        while "checking" in str(t.handle.status().state):
            await asyncio.sleep(0.1)
        for p in [*range(min(20, pieces - 2)), pieces - 1]:  # só o começo e o índice, no fim
            t.handle.add_piece(p, content[p * 65536:(p + 1) * 65536], 0)
        for _ in range(100):
            if t.meta["tracks"]:
                break
            await asyncio.sleep(0.1)
        self.assertEqual([x["lang"] for x in t.meta["tracks"]], ["pt-BR", "en"])
        self.assertFalse(t.handle.status().is_finished)
        token = {"X-Omat-Token": self.app.token}
        self.assertEqual((await self.client.get("/media/", headers=token)).status, 200)
        self.assertEqual((await self.client.get("/api/state", headers=token)).status, 401)

    async def test_guards(self):
        r = await self.client.post("/api/kodi/scan", data="x=1")
        self.assertEqual(r.status, 415)
        r = await self.client.get("/api/state", headers={"Host": "evil.example.com"})
        self.assertEqual(r.status, 403)
        await self.post("torrents", {"magnet": "file:///etc/passwd"}, 400)
        await self.post("torrents", {"id": "naoexiste"}, 400)
        self.app.cfg.password = "çenha"
        self.assertEqual((await self.client.get("/media/")).status, 401)
        for path in ("/", "/api/settings", "/sw.js", "/static/app.js"):
            self.assertEqual((await self.client.get(path)).status, 401, path)
        for path in ("/manifest.webmanifest", "/static/icon-192.png"):  # o sistema baixa sem senha
            self.assertEqual((await self.client.get(path)).status, 200, path)
        import base64
        auth = "Basic " + base64.b64encode("kodi:çenha".encode()).decode()
        self.assertEqual((await self.client.get("/media/", headers={"Authorization": auth})).status, 200)


if __name__ == "__main__":
    unittest.main()
