"""Motor BitTorrent: downloads, streaming enquanto baixa, legendas e faixas."""
import asyncio
import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path, PurePosixPath
from urllib.parse import quote

import libtorrent as lt

from . import episodes, tracks
from .config import write_private

VIDEO = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".webm", ".ogv", ".mpg", ".mpeg", ".ts", ".m2ts", ".wmv"}
SUBS = {".srt", ".ass", ".ssa", ".sub", ".idx", ".vtt"}
AUDIO = {".mp3", ".flac", ".ogg", ".opus", ".m4a", ".aac", ".wav", ".wma", ".ape"}
FOLDERS = {"movie": "Filmes", "series": "Series", "audio": "Musica", "video": "Videos", "podcast": "Podcasts"}
READAHEAD = 16 << 20
ARCHIVE = "https://archive.org/download/"


class EngineError(Exception):
    pass


def safe_name(text):
    return re.sub(r'[\x00-\x1f/\\:*?"<>|]+', " ", text).strip(" .")[:120]


def md5(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "md5").hexdigest()


def best_versions(files, exts):
    """O Internet Archive guarda o mesmo vídeo em vários formatos: fica o maior de cada. `files`: {índice: (caminho, tamanho)}"""
    best = {}
    for i, (p, size) in files.items():
        path = PurePosixPath(p)
        if path.suffix.lower() in exts:
            stem = re.sub(r"(?:_512kb|_vbr|_64kb|\.ia|_hd)$", "", path.stem, flags=re.I)
            rank = size, -len(path.name)
            if stem not in best or rank > best[stem][0]:
                best[stem] = rank, i
    return {i for _, i in best.values()}


def pick_files(files, meta):
    """Índices a baixar. `files`: [(caminho, tamanho)]. Vazio = todos; None = o episódio pedido não está aqui."""
    want = meta.get("file")
    if isinstance(want, int) and 0 <= want < len(files):
        return {want}
    season, episode = meta.get("season"), meta.get("episode")
    if episode:
        hits = {i: f for i, f in enumerate(files) if episodes.is_file(f[0], season, episode)}
        video = best_versions(hits, VIDEO)
        if video:
            return video | {i for i, (p, _) in hits.items() if PurePosixPath(p).suffix.lower() in SUBS}
        videos = {i: f for i, f in enumerate(files) if "sample" not in f[0].lower()}
        videos = best_versions(videos, VIDEO)
        if len(videos) > 1:
            return None
        if videos:  # um vídeo só, com nome que não diz o episódio
            return videos
    if meta.get("webseed"):
        return best_versions(dict(enumerate(files)), AUDIO if meta.get("kind") == "audio" else VIDEO)
    return set()


class Torrent:
    def __init__(self, key, handle, meta):
        self.key, self.handle, self.meta = key, handle, meta
        self.info = handle.torrent_file()
        self.flushed = False  # tudo que foi pedido já está no disco
        self.main = None  # nas verificações: (índice, caminho, tamanho) do arquivo lido
        self.ahead = READAHEAD
        self.probing = False
        self.patching = False

    @property
    def root(self):
        return Path(self.meta["path"])

    def files(self):
        """[(índice, caminho absoluto, tamanho, prioridade)]"""
        if not self.info:
            return []
        fs, prio = self.info.files(), self.handle.get_file_priorities()
        return [(i, self.root / fs.file_path(i), fs.file_size(i), prio[i] if i < len(prio) else 4)
                for i in range(fs.num_files())
                if not fs.file_flags(i) & lt.file_storage.flag_pad_file]


class Engine:
    def __init__(self, cfg, on_ready=None):
        self.cfg = cfg
        self.state = cfg.state
        self.fetch = None  # corrotina (url, início, tamanho) -> bytes
        self.archive_hashes = None  # corrotina (item) -> {arquivo: md5}
        self.stream_source = None  # caminho -> argumentos do ffprobe para ler um arquivo incompleto
        self.on_ready = on_ready  # corrotina chamada quando os arquivos ficam conhecidos
        self.on_tracks = None  # chamada quando os idiomas são lidos
        self.torrents = {}
        self.checks = {}  # verificações de idioma em curso, fora da lista de downloads
        self.readers = {}  # (key, peça) -> [Future]
        self.saving = set()
        self.tasks = set()
        self.session = None

    # ---------- ciclo de vida ----------
    async def start(self):
        cat = lt.alert.category_t
        self.session = lt.session({
            "listen_interfaces": f"0.0.0.0:{self.cfg.bt_port},[::]:{self.cfg.bt_port}",
            "alert_mask": cat.status_notification | cat.storage_notification | cat.error_notification,
            "active_downloads": 6, "active_seeds": 6, "active_limit": 20,
            "strict_end_game_mode": False,
        })
        self.apply_limits()
        shutil.rmtree(self.cfg.dir / "checagem", ignore_errors=True)  # sobra de uma queda
        for f in sorted(self.state.glob("*.json")):
            try:
                self.restore(f)
            except Exception as e:
                print(f"não consegui restaurar {f.stem}: {e}")
        self.spawn(self.loop())

    def restore(self, f):
        meta = json.loads(f.read_text())
        resume = f.with_suffix(".fastresume")
        if resume.exists():
            p = lt.read_resume_data(resume.read_bytes())
        else:
            p = lt.parse_magnet_uri(meta["magnet"])
        p.save_path = meta["path"]
        t = Torrent(f.stem, self.session.add_torrent(p), meta)
        t.flushed = bool(meta.get("sealed"))
        self.torrents[f.stem] = t
        self.spawn(self.patch(t))
        if not meta.get("heard"):
            self.spawn(self.probe(t))

    def spawn(self, coro):
        task = asyncio.ensure_future(coro)
        self.tasks.add(task)

        def done(t):
            self.tasks.discard(t)
            if not t.cancelled() and t.exception():
                print(f"erro em segundo plano: {t.exception()!r}")
        task.add_done_callback(done)
        return task

    async def stop(self):
        for t in list(self.tasks):
            t.cancel()
        self.session.pause()
        for t in self.torrents.values():
            self.save_resume(t)
        end = time.monotonic() + 8
        while self.saving and time.monotonic() < end:
            self.alerts()
            await asyncio.sleep(0.05)

    def apply_limits(self):
        self.session.apply_settings({"download_rate_limit": self.cfg["down_kib"] * 1024,
                                     "upload_rate_limit": self.cfg["up_kib"] * 1024})

    def save_resume(self, t):
        if t.handle.is_valid():
            self.saving.add(t.key)
            t.handle.save_resume_data(lt.torrent_handle.save_info_dict)

    def save_meta(self, t):
        write_private(self.state / f"{t.key}.json", json.dumps(t.meta, ensure_ascii=False).encode())

    async def loop(self):
        tick = 0
        while True:
            try:
                self.alerts()
                tick += 1
                if tick % 50 == 0:
                    self.check_ratio()
                if tick % 600 == 0:
                    for t in self.torrents.values():
                        if t.handle.need_save_resume_data():
                            self.save_resume(t)
            except Exception as e:
                print(f"erro no motor: {e!r}")
            await asyncio.sleep(0.1)

    def by_handle(self, handle):
        return next((t for t in [*self.torrents.values(), *self.checks.values()] if t.handle == handle), None)

    def alerts(self):
        for a in self.session.pop_alerts():
            t = self.by_handle(a.handle) if isinstance(a, lt.torrent_alert) else None
            if not t:
                continue
            if isinstance(a, lt.metadata_received_alert):
                self.ready(t)
            elif isinstance(a, lt.read_piece_alert):
                for f in self.readers.pop((t.key, a.piece), []):
                    if not f.done():
                        f.set_result(None if a.error.value() else a.buffer)
            elif isinstance(a, lt.torrent_finished_alert):
                t.handle.flush_cache()
            elif isinstance(a, lt.cache_flushed_alert):
                if t.handle.status().is_finished and not t.flushed and self.checks.get(t.key) is not t:
                    t.flushed = True
                    self.save_resume(t)
                    if not t.meta.get("heard"):
                        self.spawn(self.probe(t))
            elif isinstance(a, lt.save_resume_data_alert):
                write_private(self.state / f"{t.key}.fastresume", lt.write_resume_data_buf(a.params))
                self.saving.discard(t.key)
            elif isinstance(a, lt.save_resume_data_failed_alert):
                self.saving.discard(t.key)

    def check_ratio(self):
        limit = self.cfg["ratio"]
        for t in self.torrents.values():
            s = t.handle.status()
            if limit and t.flushed and not t.meta.get("paused") \
                    and s.all_time_upload >= limit * max(s.total_wanted, 1):
                self.pause(t.key)

    # ---------- comandos ----------
    def ready(self, t):
        """Metadados conhecidos: escolhe arquivos e dispara as legendas."""
        t.info = t.handle.torrent_file()
        if self.checks.get(t.key) is t:
            return
        fs = t.info.files()
        files = [(fs.file_path(i), fs.file_size(i)) for i in range(fs.num_files())]
        want = pick_files(files, t.meta)
        t.meta["missing"] = want is None
        if want or want is None:
            want = want or set()
            t.handle.prioritize_files([4 if i in want else 0 for i in range(len(files))])
        self.save_meta(t)
        self.save_resume(t)
        self.spawn(self.patch(t))
        self.spawn(self.probe(t))
        if self.on_ready:
            self.spawn(self.on_ready(t))

    def parse(self, source):
        try:
            if isinstance(source, bytes):
                p = lt.load_torrent_buffer(source)
            else:
                p = lt.parse_magnet_uri(source)
                have = set(p.trackers)
                extra = [x for x in self.cfg["trackers"] if x not in have]
                p.trackers = list(p.trackers) + extra
                p.tracker_tiers = list(p.tracker_tiers) + [1] * len(extra)
        except (RuntimeError, ValueError) as e:
            raise EngineError(f"torrent inválido: {e}") from None
        return p

    def add(self, source, meta):
        """`source`: bytes de um .torrent ou magnet URI."""
        p = self.parse(source)
        key = str(p.info_hashes.get_best())
        if key in self.checks:
            self.drop_check(self.checks[key])
        if key in self.torrents:
            old = self.torrents[key]
            if old.info:  # outro episódio do mesmo pacote: soma aos arquivos já pedidos
                files = [(old.info.files().file_path(i), old.info.files().file_size(i)) for i in range(old.info.num_files())]
                old_want = {i for i, *_, prio in old.files() if prio}
                want = pick_files(files, {**meta, "webseed": False}) or set()
                if want - old_want:
                    self.select(key, want | old_want)
            self.resume(key)
            return old
        folder = self.cfg.downloads / FOLDERS.get(meta.get("kind"), "Outros")
        title = safe_name(meta.get("title") or "")
        if title:
            year = meta.get("year")
            folder /= f"{title} ({year})" if year else title
        folder.mkdir(parents=True, exist_ok=True)
        meta = {**meta, "path": str(folder), "added": time.time(), "subs": meta.get("subs", []), "tracks": []}
        meta["name"] = meta.get("name") or p.name or (p.ti.name() if p.ti else "") or key
        if not isinstance(source, bytes):
            meta["magnet"] = source
        p.save_path = str(folder)
        p.flags &= ~lt.torrent_flags.duplicate_is_error
        t = Torrent(key, self.session.add_torrent(p), meta)
        self.torrents[key] = t
        self.save_meta(t)
        if t.info:
            self.ready(t)
        return t

    def find(self, key):
        if key not in self.torrents:
            raise EngineError("torrent não encontrado")
        return self.torrents[key]

    def pause(self, key):
        t = self.find(key)
        t.handle.unset_flags(lt.torrent_flags.auto_managed)
        t.handle.pause()
        t.meta["paused"] = True
        self.save_meta(t)
        self.save_resume(t)

    def resume(self, key):
        t = self.find(key)
        t.handle.clear_error()
        t.handle.set_flags(lt.torrent_flags.auto_managed)
        t.handle.resume()
        t.meta["paused"] = False
        self.save_meta(t)

    def select(self, key, want):
        t = self.find(key)
        if not t.info:
            raise EngineError("ainda buscando os metadados")
        t.flushed = t.meta["sealed"] = t.meta["missing"] = False
        self.save_meta(t)
        t.handle.prioritize_files([4 if i in want else 0 for i in range(t.info.num_files())])
        t.handle.flush_cache()
        self.save_resume(t)
        self.spawn(self.patch(t))
        main = self.main_file(t)
        if main and main[0] != t.meta.get("probed"):  # outro vídeo principal, outras faixas
            t.meta["tracks"], t.meta["heard"] = [], False
            self.spawn(self.probe(t))

    def remove(self, key, files=False):
        t = self.find(key)
        self.session.remove_torrent(t.handle, lt.session.delete_files if files else lt.session.delete_partfile)
        del self.torrents[key]
        self.saving.discard(key)
        for (k, _), waiting in list(self.readers.items()):
            if k == key:
                for f in waiting:
                    f.cancel()
        for suffix in (".json", ".fastresume"):
            (self.state / (key + suffix)).unlink(missing_ok=True)
        if files:
            for s in t.meta["subs"]:
                Path(s["path"]).unlink(missing_ok=True)
            self.spawn(self.prune(t.root))

    async def prune(self, folder):
        """Apaga só pastas vazias, depois que o libtorrent terminar de remover."""
        await asyncio.sleep(2)
        for base, _, _ in os.walk(folder, topdown=False):
            try:
                os.rmdir(base)
            except OSError:
                pass

    async def patch(self, t):
        """Completa por HTTP as peças que atravessam dois arquivos de um item do Internet Archive.

        O Archive redireciona cada arquivo para um servidor, e a libtorrent só pede a um web seed
        peças que ele tenha inteiras. Sem peers, as peças de fronteira nunca chegariam. O hash
        continua sendo conferido pela libtorrent em add_piece.
        """
        if not (self.fetch and t.info and t.meta.get("webseed")) or t.patching:
            return
        t.patching = True
        try:
            fs, tries = t.info.files(), {}
            while self.torrents.get(t.key) is t and not t.handle.status().is_finished and not t.flushed:
                if t.meta.get("paused") or "checking" in str(t.handle.status().state):
                    await asyncio.sleep(5)
                    continue
                missing = self.missing(t)
                edges = {p for pieces in missing.values() for p in pieces
                         if len(t.info.map_block(p, 0, t.info.piece_size(p))) > 1}
                if not edges:
                    return
                todo = [p for p in sorted(edges) if tries.get(p, 0) < 3]
                for p in todo:
                    tries[p] = tries.get(p, 0) + 1
                    try:
                        data = b""
                        for s in t.info.map_block(p, 0, t.info.piece_size(p)):
                            pad = fs.file_flags(s.file_index) & lt.file_storage.flag_pad_file
                            data += bytes(s.size) if pad else await self.fetch(
                                ARCHIVE + quote(fs.file_path(s.file_index)), s.offset, s.size)
                    except Exception:  # rede instável ou arquivo vizinho alterado: tenta de novo
                        continue
                    if self.torrents.get(t.key) is not t:
                        return
                    t.handle.add_piece(p, data, 0)
                    tries[p] = 3  # chegou inteira: se o hash não bater agora, não baterá nunca
                if not todo and {p for pieces in missing.values() for p in pieces} == edges:
                    await self.seal(t, missing)
                    return
                await asyncio.sleep(3)
        finally:
            t.patching = False

    def missing(self, t):
        """índice do arquivo pedido -> peças que ainda faltam nele"""
        out = {}
        for i, _, size, prio in t.files():
            if prio and size:
                first, last = t.info.map_file(i, 0, 1).piece, t.info.map_file(i, size - 1, 1).piece
                pieces = [p for p in range(first, last + 1) if not t.handle.have_piece(p)]
                if pieces:
                    out[i] = pieces
        return out

    async def seal(self, t, missing):
        """Conclui um item do Archive cujas peças de fronteira não podem mais ser validadas.

        O Archive reescreve arquivos auxiliares (meta.xml, miniatura) depois de criar o torrent, e a
        peça que o vídeo divide com eles deixa de bater. Só o trecho do vídeo é buscado, e o arquivo
        inteiro é conferido com o MD5 publicado pelo Archive.
        """
        fs = t.info.files()
        hashes = await self.archive_hashes(PurePosixPath(fs.file_path(0)).parts[0])
        t.handle.unset_flags(lt.torrent_flags.auto_managed)
        t.handle.pause()
        t.handle.flush_cache()
        await asyncio.sleep(1)
        try:
            for i, pieces in missing.items():
                path = t.root / fs.file_path(i)
                for p in pieces:
                    for s in t.info.map_block(p, 0, t.info.piece_size(p)):
                        if s.file_index == i:
                            data = await self.fetch(ARCHIVE + quote(fs.file_path(i)), s.offset, s.size)
                            path.parent.mkdir(parents=True, exist_ok=True)
                            with open(os.open(path, os.O_RDWR | os.O_CREAT, 0o644), "r+b") as f:
                                f.seek(s.offset)
                                f.write(data)
                want = hashes.get(fs.file_path(i).split("/", 1)[1])
                if not want or await asyncio.to_thread(md5, path) != want:
                    raise EngineError(f"{path.name}: o arquivo não confere com o MD5 do Internet Archive")
            if self.torrents.get(t.key) is not t:
                return
            t.meta["sealed"] = t.flushed = True
            self.save_meta(t)
            self.save_resume(t)
            if not t.meta.get("heard"):
                self.spawn(self.probe(t))
        finally:
            if self.torrents.get(t.key) is t and not t.meta.get("paused"):
                t.handle.set_flags(lt.torrent_flags.auto_managed)
                t.handle.resume()

    # ---------- consulta ----------
    def snapshot(self, t):
        s = t.handle.status()
        wanted, done = s.total_wanted, s.total_wanted_done
        if t.meta.get("sealed"):
            done = wanted
        state = "erro" if s.errc.value() else "pausado" if t.meta.get("paused") else \
            "metadados" if not t.info else "verificando" if "checking" in str(s.state) else \
            "sem episódio" if t.meta.get("missing") else "semeando" if s.is_finished or t.meta.get("sealed") else "na fila" if s.flags & lt.torrent_flags.paused else "baixando"
        progress = t.handle.file_progress() if t.info else []
        return {
            "key": t.key, "name": t.meta["name"], "title": t.meta.get("title", ""), "kind": t.meta.get("kind", ""),
            "state": state, "error": s.errc.message() if s.errc.value() else "",
            "progress": done / wanted if wanted else 0, "size": wanted, "done": done,
            "down": s.download_payload_rate, "up": s.upload_payload_rate,
            "peers": s.num_peers, "seeds": s.num_seeds,
            "ratio": s.all_time_upload / wanted if wanted else 0,
            "added": t.meta["added"], "tracks": t.meta["tracks"], "probing": t.probing,
            "missing": bool(t.meta.get("missing")), "subs": [{"lang": x["lang"], "name": Path(x["path"]).name} for x in t.meta["subs"]],
            "files": [{"index": i, "path": str(p.relative_to(t.root)), "size": size, "wanted": bool(prio),
                       "done": size if prio and t.meta.get("sealed") else progress[i] if i < len(progress) else 0,
                       "media": p.suffix.lower() in VIDEO | AUDIO}
                      for i, p, size, prio in t.files()],
        }

    def main_file(self, t):
        """(índice, caminho) do maior arquivo de mídia escolhido."""
        media = [f for f in t.files() if f[3] and f[1].suffix.lower() in VIDEO | AUDIO]
        return max(media, key=lambda f: f[2])[:2] if media else None

    # ---------- streaming ----------
    def pending(self):
        """caminho -> (torrent, índice, tamanho) de tudo que ainda não está inteiro no disco."""
        return {p: (t, i, size) for t in self.torrents.values() if not t.flushed
                for i, p, size, prio in t.files() if prio}

    async def read(self, t, index, start, end, timeout=90):
        """Gera os bytes [start, end) de um arquivo, priorizando as peças que faltam."""
        size, total = t.info.piece_length(), t.info.num_pieces()
        t.handle.clear_piece_deadlines()  # após um salto, o trecho antigo não disputa banda
        while start < end:
            at = t.info.map_file(index, start, 1)
            ahead = max(1, t.ahead // size)
            last = t.info.map_file(index, end - 1, 1).piece
            for n, p in enumerate(range(at.piece, min(at.piece + ahead, last + 1, total))):
                if not t.handle.have_piece(p):
                    if t.main:
                        t.handle.piece_priority(p, 7)
                    t.handle.set_piece_deadline(p, n * 300)
            limit, turn = time.monotonic() + timeout, 0
            while not t.handle.have_piece(at.piece):
                turn += 1
                if turn % 20 == 0:  # outro leitor pode ter limpado os prazos
                    t.handle.set_piece_deadline(at.piece, 0)
                if t not in (self.torrents.get(t.key), self.checks.get(t.key)) or t.meta.get("paused") or time.monotonic() > limit:
                    raise EngineError("trecho ainda não disponível")
                await asyncio.sleep(0.1)
            future = asyncio.get_running_loop().create_future()
            waiting = self.readers.setdefault((t.key, at.piece), [])
            waiting.append(future)
            if len(waiting) == 1:
                t.handle.read_piece(at.piece)
            data = await asyncio.wait_for(future, 30)
            if not data:
                raise EngineError("falha ao ler do disco")
            chunk = bytes(data[at.start:at.start + end - start])
            yield chunk
            start += len(chunk)

    # ---------- faixas e legendas ----------
    async def probe(self, t):
        """Lê os idiomas verdadeiros, já no começo do download.

        Enquanto o arquivo está incompleto a leitura passa pela própria pasta de mídia, que
        prioriza as poucas peças necessárias: cabeçalho, em alguns formatos o fim e, se as
        faixas não dizem o idioma, os trechos a ouvir.
        """
        if not shutil.which("ffprobe") or t.probing:
            return
        t.probing = True
        try:
            for wait in (5, 10, 20, 40, 60, 120, 300, 600):
                while t.meta.get("paused"):
                    await asyncio.sleep(5)
                main = self.torrents.get(t.key) is t and self.main_file(t)
                if not main:
                    return
                index, path = main
                whole = t.flushed
                if whole:
                    source = ["file:" + str(path)]
                elif self.stream_source:
                    source = self.stream_source(path)
                else:
                    return
                found, duration = await tracks.read(source)
                if found and self.keep_tracks(t, index, found):
                    done = await tracks.listen(source, found, duration, self.cfg.dir / "modelos")
                    # Sem o modelo instalado, fica para quando ele existir.
                    if self.keep_tracks(t, index, found, done or whole and tracks.can_listen()) and t.meta["heard"]:
                        return
                if whole:
                    return  # arquivo completo: insistir não muda nada
                await asyncio.sleep(wait)
        finally:
            t.probing = False

    def keep_tracks(self, t, index, found, heard=False):
        now = self.torrents.get(t.key) is t and self.main_file(t)
        if not now or now[0] != index:
            return False
        t.meta |= {"tracks": found, "probed": index, "heard": heard}
        self.save_meta(t)
        if self.on_tracks:
            self.on_tracks(t)
        return True

    # ---------- verificação antes de baixar ----------
    async def check(self, source, meta, address, trust=False, limit=120):
        """Baixa só o necessário para saber o idioma e apaga em seguida. `address`: chave -> origem do ffprobe."""
        p = self.parse(source)
        key = str(p.info_hashes.get_best())
        if key in self.torrents:
            raise EngineError("este torrent já está nos downloads; veja o idioma lá")
        if key in self.checks:
            raise EngineError("este torrent já está sendo verificado")
        folder = self.cfg.dir / "checagem" / key
        folder.mkdir(parents=True, exist_ok=True)
        p.save_path = str(folder)
        p.flags &= ~(lt.torrent_flags.auto_managed | lt.torrent_flags.paused)  # não espera na fila
        # Nenhum arquivo é pedido, só os trechos lidos. Sem isto, os seeds seriam dispensados a cada pausa.
        self.session.apply_settings({"close_redundant_connections": False})
        t = Torrent(key, self.session.add_torrent(p), {**meta, "path": str(folder)})
        self.checks[key] = t
        t.ahead = 3 << 20
        try:
            async with asyncio.timeout(limit):
                while not t.info:
                    await asyncio.sleep(0.2)
                fs = t.info.files()
                files = [(fs.file_path(i), fs.file_size(i)) for i in range(fs.num_files())]
                want = pick_files(files, meta)
                if want is None:
                    raise EngineError("este episódio não está no pacote")
                want = want or range(len(files))
                media = [i for i in want if PurePosixPath(files[i][0]).suffix.lower() in VIDEO | AUDIO]
                if not media:
                    raise EngineError("nenhum áudio ou vídeo neste torrent")
                main = max(media, key=lambda i: files[i][1])
                t.handle.prioritize_files([0] * len(files))
                t.main = main, t.root / files[main][0], files[main][1]
                return await tracks.examine(address(key), self.cfg.dir / "modelos", trust)
        except TimeoutError:
            raise EngineError("os peers não enviaram o trecho a tempo") from None
        finally:
            self.drop_check(t)

    def drop_check(self, t):
        if self.checks.get(t.key) is t:
            del self.checks[t.key]
            if not self.checks:
                self.session.apply_settings({"close_redundant_connections": True})
            self.session.remove_torrent(t.handle, lt.session.delete_files)
            self.spawn(self.clean(t.root))

    @staticmethod
    async def clean(folder):
        await asyncio.sleep(2)
        shutil.rmtree(folder, ignore_errors=True)

    def save_subtitle(self, t, code, data):
        """Grava `<vídeo>.<idioma>.srt` ao lado do vídeo, como o Kodi espera."""
        main = self.main_file(t)
        if not main:
            raise EngineError("nenhum vídeo neste torrent")
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                text = data.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if "-->" not in text:
            raise EngineError("o arquivo recebido não é uma legenda")
        code = re.sub(r"[^A-Za-z-]", "", code)[:8] or "und"
        ext = ".vtt" if text.lstrip().startswith("WEBVTT") else ".srt"
        # O Kodi separa o nome em pontos e hífens: "pt-BR" viraria "br", bretão. Já "pob" ele entende.
        suffix = "pob" if code == "pt-BR" else code
        path = main[1].with_name(f"{main[1].stem}.{suffix}{ext}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        t.meta["subs"] = [s for s in t.meta["subs"] if s["path"] != str(path)] + [{"lang": code, "path": str(path)}]
        self.save_meta(t)
        return path
