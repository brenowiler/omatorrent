"""Trackers públicos: lista atualizada todo dia (github.com/ngosang/trackerslist) e contagem de seeds."""
import asyncio
import base64
import re
import secrets
import struct
import time
from collections import Counter
from urllib.parse import parse_qs, urlsplit

from aiohttp import ClientError, ClientTimeout

from .config import write_private
from .sources import SourceError

LISTS = {"best": "trackers_best.txt", "all": "trackers_all.txt"}
MIRRORS = ("https://raw.githubusercontent.com/ngosang/trackerslist/master/", "https://ngosang.github.io/trackerslist/")
DAY = 86400
MAX_HASHES = 70  # por pacote; o protocolo aceita 74
ENOUGH = 3  # respostas para acreditar que ninguém tem o torrent


def valid(line):
    parts = urlsplit(line)
    try:
        return parts.scheme in ("udp", "http", "https") and "." in (parts.hostname or "") and parts.port != 0 \
            and not parts.hostname.endswith(".i2p") and not re.search(r"\s", line)
    except ValueError:
        return False


class TrackerList:
    def __init__(self, cfg, get):
        self.cfg, self.get = cfg, get
        self.file = cfg.dir / "trackers.txt"
        self.error = ""

    def load(self):
        """Primeira linha: qual lista é."""
        try:
            which, *lines = self.file.read_text().splitlines()
        except (OSError, ValueError):
            which, lines = "", []
        self.which = which
        self.cfg.listed = lines if which == self.cfg["tracker_list"] else []

    def updated(self):
        return self.file.stat().st_mtime if self.cfg.listed else 0

    async def refresh(self):
        self.load()
        which = self.cfg["tracker_list"]
        if which not in LISTS or time.time() - self.updated() < DAY:
            return
        for base in MIRRORS:
            try:
                text = (await self.get(base + LISTS[which])).decode("utf-8", "replace")
            except (SourceError, ClientError, TimeoutError) as e:
                self.error = type(e).__name__
                continue
            found = [x for x in dict.fromkeys(line.strip() for line in text.splitlines()) if x and valid(x)][:150]
            if found:
                write_private(self.file, "\n".join([which, *found]).encode())
                self.error = ""
                self.load()
                return
        # Sem rede, segue com a última lista boa.

    async def run(self):
        while True:
            await self.refresh()
            await asyncio.sleep(3600)


def torrent_hash(link):
    """Hash v1 em bytes, ou None quando só o .torrent o conhece."""
    text = link.get("hash") or ""
    if not text and str(link.get("url", "")).startswith("magnet:"):
        for xt in parse_qs(urlsplit(link["url"]).query).get("xt", []):
            if xt.startswith("urn:btih:"):
                text = xt[9:]
    try:
        raw = bytes.fromhex(text) if len(text) == 40 else base64.b32decode(text.upper()) if len(text) == 32 else b""
    except ValueError:
        return None
    return raw if len(raw) == 20 else None


class Udp(asyncio.DatagramProtocol):
    def __init__(self):
        self.reply = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        if self.reply and not self.reply.done() and data[4:8] == self.tid:
            self.reply.set_result(data)

    def error_received(self, exc):
        if self.reply and not self.reply.done():
            self.reply.set_exception(exc)

    async def ask(self, prefix, action, body=b""):
        for wait in (1.5, 2):  # UDP se perde: uma segunda tentativa
            self.tid = secrets.token_bytes(4)
            self.reply = asyncio.get_running_loop().create_future()
            self.transport.sendto(prefix + struct.pack(">I", action) + self.tid + body)
            try:
                data = await asyncio.wait_for(self.reply, wait)
            except TimeoutError:
                continue
            if len(data) < 8 or struct.unpack(">I", data[:4])[0] != action:
                raise OSError("tracker recusou")
            return data[8:]
        raise TimeoutError


async def scrape(url, hashes):
    """Pergunta a um tracker UDP (BEP 15) quantos seeds cada hash tem. Não anuncia nem conecta a peers."""
    parts = urlsplit(url)
    transport, udp = await asyncio.wait_for(asyncio.get_running_loop().create_datagram_endpoint(
        Udp, remote_addr=(parts.hostname, parts.port or 80)), 3)
    try:
        session = (await udp.ask(struct.pack(">Q", 0x41727101980), 0))[:8]
        out = {}
        for i in range(0, len(hashes), MAX_HASHES):
            part = hashes[i:i + MAX_HASHES]
            data = await udp.ask(session, 2, b"".join(part))
            out |= {h: struct.unpack_from(">I", data, n * 12)[0] for n, h in enumerate(part) if len(data) >= n * 12 + 12}
        return out
    finally:
        transport.close()


async def seeds(hashes, trackers):
    """hash -> seeds; ausente quando não dá para afirmar."""
    if not hashes:
        return {}
    answers = await asyncio.gather(*(scrape(t, hashes) for t in trackers), return_exceptions=True)
    answers = [a for a in answers if isinstance(a, dict)]
    out = {}
    for h in hashes:
        got = [a[h] for a in answers if h in a]
        if got and (max(got) or len(got) >= ENOUGH):
            out[h] = max(got)
    return out


async def link_status(http, url):
    """"" se o link responde; senão o motivo. None quando não dá para afirmar."""
    try:
        async with http.get(url, headers={"Range": "bytes=0-1"}, timeout=ClientTimeout(total=8)) as r:
            if r.status in (401, 403, 429):
                return None  # pode aceitar o Kodi e recusar o teste
            if r.status >= 400:
                return f"fora do ar (HTTP {r.status})"
            return "abre uma página, não um vídeo" if r.content_type == "text/html" else ""
    except TimeoutError:
        return "não respondeu"
    except (ClientError, OSError, ValueError):
        return "fora do ar"


async def alive(items, http, trackers):
    """id -> {"seeds"} ou {"dead"}, de quem deu para verificar. `items`: {id: item}"""
    hashes = {i: h for i, x in items.items() if not x.get("webseed") and not x.get("seeds") and (h := torrent_hash(x["link"]))}
    # Os trackers que os próprios resultados citam conhecem melhor aqueles torrents.
    own = Counter(t for i in hashes for t in items[i]["link"].get("trackers") or [])
    ask = [t for t in dict.fromkeys([*(t for t, _ in own.most_common(4)), *trackers]) if t.startswith("udp://") and valid(t)][:12]
    direct = [i for i, x in items.items() if x.get("direct")][:40]
    limit = asyncio.Semaphore(8)

    async def test(i):
        async with limit:
            return await link_status(http, items[i]["link"]["stream"])
    count, *links = await asyncio.gather(seeds(list(dict.fromkeys(hashes.values())), ask), *map(test, direct))
    out = {i: {"seeds": count[h]} for i, h in hashes.items() if h in count}
    return out | {i: {"dead": why, "up": not why} for i, why in zip(direct, links) if why is not None}
