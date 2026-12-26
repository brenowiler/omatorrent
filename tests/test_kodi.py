"""Descoberta do Kodi na rede, com Kodis de mentira em endereços de loopback."""
import asyncio
import unittest

import aiohttp
from aiohttp import web
from aiohttp.test_utils import unused_port

from omatorrent import kodi


class Cfg(dict):
    port, user, password = 8787, "kodi", ""


class Find(unittest.IsolatedAsyncioTestCase):
    async def serve(self, host, port, handler):
        app = web.Application()
        app.router.add_post("/jsonrpc", handler)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        await web.TCPSite(runner, host, port).start()

    async def test_find(self):
        port, tcp = unused_port(), unused_port()

        async def free(request):
            method = (await request.json())["method"]
            return web.json_response({"result": "pong" if method == "JSONRPC.Ping" else {"System.FriendlyName": "Sala"}})

        async def locked(request):
            return web.Response(status=401, headers={"WWW-Authenticate": 'Basic realm="XBMC"'})

        async def router(request):
            return web.Response(status=401, headers={"WWW-Authenticate": 'Basic realm="Roteador"'})

        async def other(request):
            return web.Response(text="[1]")

        async def raw(reader, writer):
            await reader.read(500)
            writer.write(b'{"id":1,"jsonrpc":"2.0","result":"pong"}')
            await writer.drain()
            writer.close()
        for n, handler in enumerate((free, locked, router, other), 1):
            await self.serve(f"127.0.0.{n}", port, handler)
        server = await asyncio.start_server(raw, "127.0.0.5", tcp)
        self.addCleanup(server.close)
        found = await kodi.find([f"127.0.0.{n}" for n in range(1, 20)], (port,), tcp)
        self.assertEqual([(f["host"][-1], f["name"], f["locked"], bool(f["url"])) for f in sorted(found, key=lambda f: f["host"])],
                         [("1", "Sala", False, True), ("2", "Kodi", True, True), ("5", "Kodi", False, False)])

    async def test_shortcut_is_not_toggled_off(self):
        port, favourites = unused_port(), []

        async def handler(request):
            b = await request.json()
            if b["method"] == "Favourites.GetFavourites":
                return web.json_response({"result": {"favourites": favourites or None}})
            if b["method"] == "Files.GetDirectory":
                return web.json_response({"error": {"message": "Invalid params."}})
            favourites.append(b["params"])
            return web.json_response({"result": "OK"})
        await self.serve("127.0.0.1", port, handler)
        cfg = Cfg(public_url="", kodi={"url": f"http://127.0.0.1:{port}", "user": "", "password": ""})
        async with aiohttp.ClientSession() as http:
            self.assertEqual([await kodi.shortcut(cfg, http), await kodi.shortcut(cfg, http)], [True, False])
            self.assertFalse(await kodi.reaches(cfg, http))
        self.assertEqual(favourites[0]["windowparameter"], "http://127.0.0.1:8787/media/")

    def test_only_home_networks(self):
        self.assertEqual(str(kodi.home_network("192.168.1.37")), "192.168.1.0/24")
        for ip in ("127.0.0.1", "8.8.8.8", "100.64.0.3"):
            with self.assertRaises(RuntimeError):
                kodi.home_network(ip)


if __name__ == "__main__":
    unittest.main()
