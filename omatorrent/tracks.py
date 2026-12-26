"""Idioma real das faixas: primeiro as etiquetas do arquivo (ffprobe), depois a fala (Whisper, local)."""
import asyncio
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from . import lang
from .config import write_private

WINDOWS = (0.3, 0.55, 0.8)  # pontos do arquivo ouvidos, até um deles convencer
SECONDS = 25
EARLY = (20, 75, 130)  # em segundos, quando não dá para saltar no arquivo
# Medido com filmes e audiolivros de idioma conhecido: com menos fala ou confiança, o modelo chuta.
MIN_SPEECH, MIN_SURE = 3, 0.8
_one = asyncio.Semaphore(1)  # um arquivo por vez: o modelo ocupa vários núcleos


def can_listen():
    return bool(shutil.which("ffmpeg") and importlib.util.find_spec("faster_whisper"))


def _input(source):
    """`source`: opções e, por último, o endereço. Pela rede, só HTTP: um .m3u8 não abre arquivos locais."""
    net = ["-protocol_whitelist", "http,https,httpproxy,tcp,tls,crypto"] if source[-1].startswith("http") else []
    return [*net, *source[:-1], "-i", source[-1]]


async def _run(*args, timeout):
    proc = await asyncio.create_subprocess_exec(
        *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        return out
    except TimeoutError:
        return b""
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def read(source, timeout=120):
    """-> (faixas, duração em segundos)"""
    out = await _run("ffprobe", "-v", "error", "-show_entries",
                     "stream=codec_type,codec_name:stream_tags=language,title:format=duration", "-of", "json",
                     *_input(source), timeout=timeout)
    try:
        data = json.loads(out or b"{}")
    except ValueError:
        return [], 0
    found = [{"type": s["codec_type"], "codec": s.get("codec_name", ""), "lang": lang.track(s.get("tags") or {})}
             for s in data.get("streams", []) if s.get("codec_type") in ("audio", "subtitle")]
    try:
        return found, float(data["format"]["duration"])
    except (KeyError, ValueError):
        return found, 0


def unsure(tracks, trust=False):
    """Posições (entre as faixas de áudio) que valem a pena ouvir."""
    audio = [t for t in tracks if t["type"] == "audio"]
    # Muitos programas etiquetam qualquer arquivo de faixa única como inglês.
    alone = not trust and len(audio) == 1 and audio[0]["lang"] == "en"
    return [i for i, t in enumerate(audio) if not t.get("heard") and (alone or not t["lang"])][:4]


async def examine(source, models, trust=False):
    """Lê e, se preciso, ouve um arquivo remoto baixando pouco. `trust`: aceita toda etiqueta. -> faixas"""
    found, duration = await read(source, 20)
    starts = None
    if not found:  # MP4 fragmentado, sem índice: o ffprobe o percorreria inteiro
        source, starts = ["-seekable", "0", *source], EARLY
        found, duration = await read(source, 30)
    if found:
        await listen(source, found, duration, models, starts, trust)
    return found


async def listen(source, tracks, duration, models, starts=None, trust=False):
    """Preenche o idioma das faixas incertas. -> True se todas ficaram resolvidas."""
    todo = unsure(tracks, trust)
    if not todo:
        return True
    if not can_listen():
        return False
    audio = [t for t in tracks if t["type"] == "audio"]
    starts = starts or ([duration * x for x in WINDOWS] if duration > 3 * SECONDS else [0])
    async with _one:
        with tempfile.TemporaryDirectory(prefix="omat-") as tmp:
            env = {**os.environ, "HF_HUB_DISABLE_TELEMETRY": "1"}
            child = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "omatorrent.listen", str(models), env=env, cwd=Path(__file__).parent.parent,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            try:
                for i in todo:
                    await _hear(child, source, i, audio[i], starts, Path(tmp) / "a.pcm")
            except (OSError, ValueError, TimeoutError):  # modelo indisponível
                return False
            finally:
                if child.returncode is None:
                    child.kill()
                    await child.wait()
    return not unsure(tracks)


async def _hear(child, source, index, track, starts, pcm):
    quiet = 0
    for start in starts:
        pcm.unlink(missing_ok=True)
        await _run("ffmpeg", "-v", "error", "-ss", f"{start:.1f}", *_input(source), "-map", f"0:a:{index}",
                   "-t", str(SECONDS), "-ac", "1", "-ar", "16000", "-f", "f32le", str(pcm), timeout=60)
        if not pcm.exists() or pcm.stat().st_size < 16000 * 4:
            continue
        child.stdin.write(f"{pcm}\n".encode())
        await child.stdin.drain()
        # A primeira resposta pode incluir o download do modelo (145 MB).
        got = json.loads(await asyncio.wait_for(child.stdout.readline(), 600))
        code = lang.normalize(got["lang"])
        if code and got["speech"] >= MIN_SPEECH and got["sure"] >= MIN_SURE:
            track |= {"lang": code, "heard": True}
            return
        quiet += got["speech"] < 1
    if quiet >= 3:  # filme mudo ou instrumental
        track |= {"lang": "", "heard": True, "silent": True}


def verdict(tracks):
    """Conclusão a guardar para as próximas buscas; None se ainda falta saber algo."""
    audio = [t for t in tracks if t["type"] == "audio"]
    if not audio or any(not t["lang"] and not t.get("silent") for t in audio):
        return None
    return {"audio": sorted({t["lang"] for t in audio if t["lang"]}, key=list(lang.NAMES).index),
            "silent": all(t.get("silent") for t in audio)}


def identity(link):
    """Identifica o conteúdo de um link, sem guardar o endereço (que pode conter chave)."""
    what = f"{link['hash']}:{link.get('file')}" if "hash" in link else \
        link.get("ref") or link.get("http") or link.get("stream") or link.get("url") or ""
    if link.get("episode"):
        what += ":%d:%d" % tuple(link["episode"])
    return hashlib.sha1(what.encode()).hexdigest()


class Verdicts:
    """Idiomas já conferidos, para não ouvir duas vezes."""
    def __init__(self, path):
        self.path = path
        try:
            self.data = json.loads(path.read_text())
        except (OSError, ValueError):
            self.data = {}

    def get(self, link):
        return self.data.get(identity(link))

    def put(self, key, found):
        self.data.pop(key, None)
        self.data[key] = found
        for old in list(self.data)[:-5000]:
            del self.data[old]
        write_private(self.path, json.dumps(self.data).encode())
