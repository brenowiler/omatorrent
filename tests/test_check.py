"""Verificação de idioma antes de baixar: lê só um pedaço, por peer ou por servidor, e não deixa rastro."""
import asyncio
import shutil
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path

import libtorrent as lt
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from omatorrent import tracks
from omatorrent.config import Config
from omatorrent.server import App


def free_port():
    """A sessão do teste anterior pode ainda ocupar a porta dela."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "precisa do ffmpeg")
class Check(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = self.base = Path(self.tmp.name)
        (base / "seed").mkdir()
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anoisesrc=d=300:r=48000", "-ac", "2", "-c:a", "pcm_s16le",
                        "-metadata:s:a:0", "language=por", str(base / "seed/v.mkv")], check=True)
        cfg = Config({"OMAT_CONFIG_DIR": str(base / "cfg"), "OMAT_DOWNLOADS": str(base / "dl"), "OMAT_BT_PORT": str(free_port())})
        cfg.update(tracker_list="off", addons=[], trackers=[], torznab=[], podcasts=[], archive=False, peertube=False, eduplay=False)
        self.app = App(cfg)
        self.client = TestClient(TestServer(self.app.build()))
        await self.client.start_server()
        cfg.port, cfg.password = self.client.port, "secreta"

        async def serve(_):
            return web.FileResponse(base / "seed/v.mkv")
        fake = web.Application()
        fake.router.add_get("/v.mkv", serve)
        self.web = TestServer(fake)
        await self.web.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        await self.web.close()
        self.tmp.cleanup()

    def torrent(self, seed=None):
        fs = lt.file_storage()
        lt.add_files(fs, str(self.base / "seed/v.mkv"))
        c = lt.create_torrent(fs, 1 << 18)
        lt.set_piece_hashes(c, str(self.base / "seed"))
        if seed:
            c.add_url_seed(seed)
        return lt.bencode(c.generate())

    async def check(self, source, peer=None):
        engine, got, most = self.app.engine, 0, 0
        job = asyncio.ensure_future(engine.check(source, {}, lambda k: self.app.local_source(f"/check/{k}")))
        while not job.done():
            for t in engine.checks.values():
                if peer and not got:
                    t.handle.connect_peer(("127.0.0.1", peer))
                got = max(got, t.handle.status().total_payload_download)
            self.assertEqual(self.app.engine.torrents, {})
            await asyncio.sleep(0.05)
        self.assertEqual([x["lang"] for x in await job], ["pt"])
        self.assertLess(got, 30 << 20)  # o arquivo tem 55 MB
        self.assertEqual((engine.checks, list((self.base / "dl").rglob("*.mkv"))), ({}, []))

    async def test_web_seed(self):
        await asyncio.wait_for(self.check(self.torrent(f"http://127.0.0.1:{self.web.port}/v.mkv")), 40)

    async def test_peer(self):
        source, port = self.torrent(), free_port()
        seed = lt.session({"listen_interfaces": f"127.0.0.1:{port}", "enable_dht": False, "enable_lsd": False})
        p = lt.load_torrent_buffer(source)
        p.save_path = str(self.base / "seed")
        handle = seed.add_torrent(p)
        while not handle.status().is_seeding:
            await asyncio.sleep(0.05)
        await asyncio.wait_for(self.check(source, port), 40)
        # Depois de verificado, dá para baixar normalmente.
        t = self.app.engine.add(source, {"kind": "movie"})
        t.handle.connect_peer(("127.0.0.1", port))
        while not t.handle.status().is_finished:
            await asyncio.sleep(0.1)

    async def test_result_is_remembered(self):
        url = f"http://127.0.0.1:{self.web.port}/v.mkv"
        self.app.cfg.password = ""
        link = {"http": url, "ext": ".mkv"}
        item = self.app.sources.release("Algo", "x", link)
        self.assertEqual(item["audio"], [])
        r = await self.client.post("/api/check", json={"id": item["id"]})
        self.assertEqual((r.status, (await r.json())["audio"]), (200, ["pt"]))
        again = self.app.sources.release("Algo", "x", dict(link))
        self.assertEqual((again["audio"], again["checked"]), (["pt"], True))
        self.assertNotIn("127.0.0.1", (self.base / "cfg/idiomas.json").read_text())

    async def test_new_search_cancels_the_check(self):
        self.app.cfg.password = ""
        item = self.app.sources.release("Algo", "x", {"hash": "b" * 40, "trackers": [], "file": None})  # sem peers
        job = asyncio.ensure_future(self.client.post("/api/check", json={"id": item["id"], "auto": True}))
        while not self.app.engine.checks:
            await asyncio.sleep(0.05)
        job.cancel()
        for _ in range(60):
            if not self.app.engine.checks:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(self.app.engine.checks, {})


class Verdict(unittest.TestCase):
    def test_only_uncertain_tracks_are_heard(self):
        track = lambda code, **kw: {"type": "audio", "lang": code, **kw}  # noqa: E731
        self.assertEqual(tracks.unsure([track("pt")]), [])
        self.assertEqual(tracks.unsure([track("en")]), [0])  # etiqueta padrão de muitos programas
        self.assertEqual(tracks.unsure([track("en")], trust=True), [])
        self.assertEqual(tracks.unsure([track("en"), track("")]), [1])
        self.assertEqual(tracks.unsure([track("en", heard=True)]), [])

    def test_verdict(self):
        self.assertIsNone(tracks.verdict([{"type": "audio", "lang": ""}]))
        self.assertIsNone(tracks.verdict([{"type": "subtitle", "lang": "pt"}]))
        self.assertEqual(tracks.verdict([{"type": "audio", "lang": "", "silent": True}]), {"audio": [], "silent": True})


if __name__ == "__main__":
    unittest.main()
