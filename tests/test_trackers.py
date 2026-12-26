"""Contagem de seeds, links fora do ar e lista automática, com um tracker UDP e um servidor locais."""
import asyncio
import os
import struct
import tempfile
import time
import unittest

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

from omatorrent import trackers
from omatorrent.config import Config
from omatorrent.sources import SourceError

A, B, C = (bytes([n]) * 20 for n in (1, 2, 3))


class Tracker(asyncio.DatagramProtocol):
    def __init__(self, known):
        self.known = known

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        action, tid = struct.unpack(">I", data[8:12])[0], data[12:16]
        if action == 0:
            return self.transport.sendto(struct.pack(">I", 0) + tid + b"sessao!!", addr)
        assert data[:8] == b"sessao!!"
        body = data[16:]
        self.transport.sendto(struct.pack(">I", 2) + tid + b"".join(
            struct.pack(">III", self.known.get(body[i:i + 20], 0), 9, 1) for i in range(0, len(body), 20)), addr)


class Alive(unittest.IsolatedAsyncioTestCase):
    async def tracker(self, known):
        loop = asyncio.get_running_loop()
        transport, _ = await loop.create_datagram_endpoint(lambda: Tracker(known), local_addr=("127.0.0.1", 0))
        self.addCleanup(transport.close)
        return "udp://127.0.0.1:%d/announce" % transport.get_extra_info("sockname")[1]

    async def test_seeds(self):
        urls = [await self.tracker({A: 5}), await self.tracker({A: 7}), await self.tracker({})]
        self.assertEqual(await trackers.seeds([A, B], urls), {A: 7, B: 0})
        # Poucas respostas: não dá para dizer que ninguém tem.
        self.assertEqual(await trackers.seeds([A, B], urls[:2]), {A: 7})
        many = [struct.pack(">I", n) * 5 for n in range(150)]
        self.assertEqual(len(await trackers.scrape(urls[0], many)), 150)

    async def test_alive(self):
        app = web.Application()

        async def video(request):
            return web.Response(status=206, body=b"xx", content_type="video/mp4")

        async def page(request):
            return web.Response(text="<html>", content_type="text/html")

        async def private(request):
            return web.Response(status=403)
        app.router.add_get("/ok", video)
        app.router.add_get("/page", page)
        app.router.add_get("/403", private)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        base = f"http://127.0.0.1:{server.port}"
        items = {n: {"direct": True, "link": {"stream": f"{base}/{n}"}} for n in ("ok", "page", "403", "404")}
        items["down"] = {"direct": True, "link": {"stream": "http://127.0.0.1:1/x"}}
        items["vivo"] = {"link": {"hash": A.hex(), "trackers": []}}
        items["morto"] = {"link": {"url": "magnet:?xt=urn:btih:" + B.hex()}}
        items["informado"] = {"seeds": 3, "link": {"hash": C.hex(), "trackers": []}}
        items["arquivo"] = {"link": {"url": "http://x/1.torrent"}}
        async with aiohttp.ClientSession() as http:
            got = await trackers.alive(items, http, [await self.tracker({A: 4}) for _ in range(3)])
        self.assertEqual(got, {"ok": {"dead": "", "up": True}, "page": {"dead": "abre uma página, não um vídeo", "up": False},
                               "404": {"dead": "fora do ar (HTTP 404)", "up": False}, "down": {"dead": "fora do ar", "up": False},
                               "vivo": {"seeds": 4}, "morto": {"seeds": 0}})

    async def test_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config({"OMAT_CONFIG_DIR": tmp + "/c", "OMAT_DOWNLOADS": tmp + "/d"})
            cfg.update(trackers=["udp://meu.example.org:1/announce"])
            asked = []

            async def get(url):
                asked.append(url)
                if len(asked) == 1:
                    raise SourceError("HTTP 500")
                return b"udp://a.example.org:80/announce\n\nws://b.example.org\nhttp://c.i2p/a\nlixo\nudp://a.example.org:80/announce\n"
            lists = trackers.TrackerList(cfg, get)
            await lists.refresh()
            want = ["udp://meu.example.org:1/announce", "udp://a.example.org:80/announce"]
            self.assertEqual((cfg.announce(), len(asked)), (want, 2))  # o segundo endereço cobre o primeiro
            await lists.refresh()
            self.assertEqual(len(asked), 2)  # uma vez por dia
            os.utime(lists.file, (time.time() - 90000,) * 2)

            async def fail(url):
                raise SourceError("HTTP 500")
            lists.get = fail
            await lists.refresh()
            self.assertEqual(cfg.announce(), want)  # sem rede, fica a última
            cfg.update(tracker_list="off")
            await lists.refresh()
            self.assertEqual(cfg.announce(), want[:1])


if __name__ == "__main__":
    unittest.main()
