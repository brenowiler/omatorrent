"""Downloads HTTP, para fontes que publicam o arquivo sem torrent. Mesma interface do motor BitTorrent."""
import asyncio
import hashlib
import json
import os
import shutil
import time
from pathlib import Path

import aiohttp

from .config import write_private
from .engine import AUDIO, FOLDERS, VIDEO, Engine, EngineError, safe_name
from .sources import SourceError

CHUNK = 1 << 18
RETRIES = 5
TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=20, sock_read=60)


class Item:
    def __init__(self, key, meta):
        self.key, self.meta = key, meta
        self.info = True
        self.flushed = bool(meta.get("complete"))
        self.probing = False
        self.path = Path(meta["path"]) / meta["file_name"]
        self.part = self.path.with_name(f".{self.path.name}.part")  # oculto na pasta do Kodi
        self.size = meta.get("size") or 0
        self.done = self.size if self.flushed else self.part.stat().st_size if self.part.exists() else 0
        self.speed = 0
        self.error = ""
        self.active = False
        self.task = None

    @property
    def root(self):
        return Path(self.meta["path"])

    def files(self):
        return [(0, self.path, self.size, 4)]


class Direct(Engine):
    def __init__(self, cfg, on_ready=None):
        super().__init__(cfg, on_ready)
        self.state = cfg.dir / "direct"
        self.state.mkdir(parents=True, exist_ok=True)
        self.http = None
        self.resolve = None  # corrotina (referência) -> URL atual, para links que expiram
        self.slots = asyncio.Semaphore(3)
        self.free_at = 0

    # ---------- ciclo de vida ----------
    async def start(self):
        for f in sorted(self.state.glob("*.json")):
            try:
                t = self.torrents[f.stem] = Item(f.stem, json.loads(f.read_text()))
            except (ValueError, KeyError, OSError) as e:
                print(f"não consegui restaurar {f.stem}: {e!r}")
                continue
            if not t.flushed and not t.meta.get("paused"):
                self.launch(t)

    async def stop(self):
        tasks = list(self.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def launch(self, t):
        if not t.flushed and (not t.task or t.task.done()):
            t.error = ""
            t.task = self.spawn(self.run(t))
            if not t.meta.get("heard"):
                self.spawn(self.probe(t))

    # ---------- comandos ----------
    def add(self, link, meta):
        """`link`: {"http": url, "ext": ".mp3", "ref": referência opcional}."""
        ext = link["ext"].lower()
        if ext not in VIDEO | AUDIO:
            raise EngineError("esta fonte não informou um arquivo de áudio ou vídeo")
        key = hashlib.sha1((link.get("ref") or link["http"]).encode()).hexdigest()
        if key in self.torrents:
            self.resume(key)
            return self.torrents[key]
        folder = self.cfg.downloads / FOLDERS.get(meta.get("kind"), "Outros")
        if safe_name(meta.get("folder") or ""):
            folder /= safe_name(meta["folder"])
        name = " ".join(safe_name(meta["name"]).split()) or key
        taken = {t.path for t in self.torrents.values()}
        if (folder / (name + ext)).exists() or folder / (name + ext) in taken:
            name += f" {key[:6]}"
        folder.mkdir(parents=True, exist_ok=True)
        t = Item(key, {**meta, "path": str(folder), "file_name": name + ext, "url": link["http"],
                       "ref": link.get("ref"), "added": time.time(), "subs": [], "tracks": []})
        self.torrents[key] = t
        self.save_meta(t)
        self.launch(t)
        if self.on_ready:
            self.spawn(self.on_ready(t))
        return t

    def pause(self, key):
        t = self.find(key)
        if t.flushed:
            return
        if t.task:
            t.task.cancel()
            t.task = None  # permite retomar em seguida
        t.meta["paused"] = True
        self.save_meta(t)

    def resume(self, key):
        t = self.find(key)
        t.meta["paused"] = False
        self.save_meta(t)
        self.launch(t)

    def select(self, key, want):
        raise EngineError("este download tem um arquivo só")

    def remove(self, key, files=False):
        t = self.find(key)
        del self.torrents[key]
        if t.task:
            t.task.cancel()
        (self.state / f"{key}.json").unlink(missing_ok=True)
        t.part.unlink(missing_ok=True)
        if files:
            t.path.unlink(missing_ok=True)
            for s in t.meta["subs"]:
                Path(s["path"]).unlink(missing_ok=True)
            self.spawn(self.prune(t.root))

    # ---------- transferência ----------
    async def run(self, t):
        failures = 0
        try:
            async with self.slots:
                while True:
                    before = t.done
                    try:
                        t.active = True
                        await self.transfer(t)
                        break
                    except (aiohttp.ClientError, TimeoutError, EngineError, SourceError, ValueError) as e:
                        failures = 1 if t.done > before else failures + 1
                        if failures >= RETRIES or getattr(e, "final", False):
                            t.error = str(e) if isinstance(e, (EngineError, SourceError)) else f"falha de rede ({type(e).__name__})"
                            return
                        await asyncio.sleep(2 ** failures)
            os.replace(t.part, t.path)
            t.flushed, t.size = True, t.done
            t.meta |= {"complete": True, "size": t.size}
            self.save_meta(t)
            if not t.meta.get("heard"):
                self.spawn(self.probe(t))
        except OSError as e:
            t.error = f"não consegui gravar: {e.strerror}"
        finally:
            t.active, t.speed = False, 0

    async def transfer(self, t):
        if t.meta.get("ref") and self.resolve:
            t.meta["url"] = await self.resolve(t.meta["ref"])
        t.done = t.part.stat().st_size if t.part.exists() else 0
        headers = {"Accept-Encoding": "identity"}
        if t.done:
            headers["Range"] = f"bytes={t.done}-"
            if t.meta.get("etag"):
                headers["If-Range"] = t.meta["etag"]
        async with self.http.get(t.meta["url"], headers=headers, timeout=TIMEOUT) as r:
            total = r.headers.get("Content-Range", "").rpartition("/")[2]
            if r.status == 416 and total.isdigit() and int(total) == t.done:
                return
            if r.status not in (200, 206):
                if r.status == 416:  # o arquivo mudou no servidor: recomeça
                    t.part.unlink(missing_ok=True)
                raise EngineError(f"o servidor respondeu HTTP {r.status}")
            if r.content_type.startswith("text/"):
                raise EngineError("o servidor devolveu uma página, não o arquivo")
            resumed = r.status == 206 and r.headers.get("Content-Range", "").startswith(f"bytes {t.done}-")
            if r.status == 206 and not resumed and t.done:
                t.part.unlink(missing_ok=True)
                raise EngineError("o servidor devolveu outro trecho do arquivo")
            if not resumed:
                t.done = 0
            size = int(total) if resumed and total.isdigit() else t.done + (r.content_length or 0)
            if size - t.done > shutil.disk_usage(t.root).free:
                error = EngineError("não há espaço em disco")
                error.final = True
                raise error
            t.size = size
            etag = r.headers.get("ETag", "")
            t.meta |= {"size": size, "etag": "" if etag.startswith("W/") else etag}
            self.save_meta(t)
            mark, count = time.monotonic(), 0
            with open(t.part, "ab" if resumed else "wb") as f:
                async for chunk in r.content.iter_chunked(CHUNK):
                    f.write(chunk)
                    f.flush()
                    t.done += len(chunk)
                    count += len(chunk)
                    now = time.monotonic()
                    if now - mark >= 1:
                        t.speed, mark, count = count / (now - mark), now, 0
                    await self.throttle(len(chunk))
        if size and t.done != size:
            raise EngineError("a transferência terminou antes do fim")

    async def throttle(self, size):
        limit = self.cfg["down_kib"] * 1024
        if limit:
            self.free_at = max(self.free_at, time.monotonic()) + size / limit
            await asyncio.sleep(self.free_at - time.monotonic())

    async def read(self, t, index, start, end, timeout=90):
        """O que já baixou vem do disco; o resto, direto da origem. Assim dá para avançar no vídeo."""
        while start < end and (t.flushed or start < t.done):
            try:
                with open(t.path if t.flushed else t.part, "rb") as f:
                    f.seek(start)
                    data = f.read(min(CHUNK, end - start))
            except FileNotFoundError:  # acabou de ser concluído e renomeado
                await asyncio.sleep(0.05)
                if not t.path.exists():
                    raise EngineError("arquivo removido") from None
                continue
            if not data:
                raise EngineError("falha ao ler do disco")
            yield data
            start += len(data)
        if start >= end:
            return
        headers = {"Range": f"bytes={start}-{end - 1}", "Accept-Encoding": "identity"}
        async with self.http.get(t.meta["url"], headers=headers, timeout=TIMEOUT) as r:
            if r.status != 206:
                raise EngineError("trecho ainda não disponível")
            async for chunk in r.content.iter_chunked(CHUNK):
                yield chunk

    # ---------- consulta ----------
    def pending(self):
        # Sem tamanho conhecido não há como responder a um player.
        return {t.path: (t, 0, t.size) for t in self.torrents.values() if not t.flushed and t.size}

    def snapshot(self, t):
        state = "concluído" if t.flushed else "erro" if t.error else "pausado" if t.meta.get("paused") else \
            "baixando" if t.active else "na fila"
        return {
            "key": t.key, "name": t.meta["name"], "title": "", "kind": t.meta.get("kind", ""), "http": True,
            "state": state, "error": t.error, "progress": 1 if t.flushed else t.done / t.size if t.size else 0,
            "size": t.size, "done": t.done, "down": int(t.speed), "up": 0, "peers": 0, "seeds": 0, "ratio": 0,
            "added": t.meta["added"], "tracks": t.meta["tracks"], "probing": t.probing,
            "subs": [{"lang": x["lang"], "name": Path(x["path"]).name} for x in t.meta["subs"]],
            "files": [{"index": 0, "path": t.path.name, "size": t.size, "wanted": True, "done": t.done, "media": True}],
        }
