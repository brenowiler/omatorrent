"""Kodi: pasta HTTP navegável (fonte de mídia) e controle por JSON-RPC."""
import asyncio
import html
import ipaddress
import json
import os
import socket
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

import aiohttp

HIDDEN = (".parts", ".!ut", ".tmp")


def listing(folder: Path, root: Path, pending):
    """Entradas (nome, é_pasta, tamanho, mtime), incluindo o que ainda está baixando."""
    out = {}
    if folder.is_dir():
        for e in os.scandir(folder):
            if e.name.startswith(".") or e.name.endswith(HIDDEN) or e.is_symlink():
                continue
            s = e.stat()
            out[e.name] = (e.is_dir(), s.st_size, s.st_mtime)
    for path, (t, _, size) in pending.items():
        if folder in path.parents:
            name = path.relative_to(folder).parts[0]
            out[name] = (path.parent != folder, size, t.meta["added"])
    return sorted(((n, *v) for n, v in out.items()), key=lambda x: (not x[1], x[0].lower()))


def render(folder: Path, root: Path, entries):
    """Mesmo formato do autoindex do nginx, que o Kodi sabe interpretar."""
    title = html.escape("/" + str(folder.relative_to(root)).strip("."))
    rows = [] if folder == root else ['<a href="../">../</a>']
    for name, is_dir, size, mtime in entries:
        slash = "/" if is_dir else ""
        when = time.strftime("%d-%b-%Y %H:%M", time.gmtime(mtime))
        rows.append(f'<a href="{quote(name)}{slash}">{html.escape(name)}{slash}</a> {when} {"-" if is_dir else size}')
    return (f'<html><head><meta charset="utf-8"><title>Index of {title}</title></head><body><h1>Index of {title}</h1>'
            "<hr><pre>" + "\n".join(rows) + "\n</pre><hr></body></html>")


def local_ip(target="192.0.2.1"):
    """IP desta máquina visto na rota até `target`; nenhum pacote é enviado."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((target, 9))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def base_url(cfg, with_auth=False):
    if cfg["public_url"]:
        url = cfg["public_url"].rstrip("/")
    else:
        host = urlsplit(cfg["kodi"]["url"]).hostname
        url = f"http://{local_ip(host) if host else local_ip()}:{cfg.port}"
    if with_auth and cfg.password:
        parts = urlsplit(url)
        url = f"{parts.scheme}://{quote(cfg.user, safe='')}:{quote(cfg.password, safe='')}@{parts.netloc}{parts.path}"
    return url


def trusted_host(host, cfg):
    """Barra DNS rebinding: um site externo apontando seu domínio para esta máquina."""
    name = (urlsplit("//" + host).hostname or "").lower()
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    return "." not in name or name.endswith((".local", ".lan", ".home", ".home.arpa", ".internal", ".ts.net")) \
        or name == urlsplit(cfg["public_url"]).hostname


async def rpc(cfg, http, method, params=None):
    k = cfg["kodi"]
    if not k["url"]:
        raise RuntimeError("configure o endereço do Kodi primeiro")
    auth = aiohttp.BasicAuth(k["user"], k["password"], "utf-8") if k["user"] else None
    try:
        async with http.post(k["url"].rstrip("/") + "/jsonrpc", auth=auth, timeout=aiohttp.ClientTimeout(total=15),
                             json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}) as r:
            if r.status == 401:
                raise RuntimeError("o Kodi recusou usuário/senha")
            if r.status != 200:
                raise RuntimeError(f"o Kodi respondeu HTTP {r.status}")
            data = await r.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError):
        raise RuntimeError("não consegui falar com o Kodi neste endereço") from None
    if "error" in data:
        raise RuntimeError("Kodi: " + str(data["error"].get("message")))
    return data.get("result")


# ---------- descoberta ----------
HTTP_PORTS = (8080, 8081, 80)
TCP_PORT = 9090  # JSON-RPC sem HTTP; revela um Kodi com o controle por HTTP desligado
PING = {"jsonrpc": "2.0", "id": 1, "method": "JSONRPC.Ping"}


def home_network(ip):
    """A faixa /24 deste computador, só em redes privadas."""
    addr = ipaddress.ip_address(ip)
    if addr.is_loopback or not any(addr in ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise RuntimeError("este computador não está em uma rede doméstica; informe o endereço do Kodi abaixo")
    return ipaddress.ip_network(f"{ip}/24", strict=False)


async def is_open(host, port):
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 0.8)
        writer.close()
        return True
    except (OSError, TimeoutError):
        return False


async def identify(http, host, port):
    """O que atende nesta porta é um Kodi? Não tenta senha nenhuma."""
    url = f"http://{host}:{port}"
    try:
        async with http.post(url + "/jsonrpc", json=PING, allow_redirects=False) as r:
            if r.status == 401 and any(x in r.headers.get("WWW-Authenticate", "").lower() for x in ("xbmc", "kodi")):
                return {"host": host, "url": url, "name": "Kodi", "locked": True}
            if r.status != 200 or json.loads(await r.content.read(4096)).get("result") != "pong":
                return None
        ask = {**PING, "method": "XBMC.GetInfoLabels", "params": {"labels": ["System.FriendlyName"]}}
        async with http.post(url + "/jsonrpc", json=ask) as r:
            name = (json.loads(await r.content.read(4096)).get("result") or {}).get("System.FriendlyName")
        return {"host": host, "url": url, "name": str(name or "Kodi")[:80], "locked": False}
    except (aiohttp.ClientError, TimeoutError, OSError, ValueError, AttributeError):
        return None


async def raw_ping(host, port):
    writer = None
    try:
        async with asyncio.timeout(3):
            reader, writer = await asyncio.open_connection(host, port)
            writer.write(json.dumps(PING).encode())
            return b"pong" in await reader.read(4096)
    except (OSError, TimeoutError):
        return False
    finally:
        if writer:
            writer.close()


async def find(hosts, http_ports=HTTP_PORTS, tcp_port=TCP_PORT):
    """Procura Kodis nos endereços dados. -> [{"host", "url", "name", "locked"}]"""
    limit = asyncio.Semaphore(256)

    async def probe(host, port):
        async with limit:
            return (host, port) if await is_open(host, port) else None
    ports = (*http_ports, tcp_port)
    opened = [x for x in await asyncio.gather(*(probe(h, p) for h in hosts for p in ports)) if x]
    # Sem proxy: é tudo na rede local.
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4)) as http:
        by_http = await asyncio.gather(*(identify(http, h, p) for h, p in opened if p != tcp_port))
    out = {}
    for f in by_http:
        if f:
            out.setdefault(f["host"], f)
    rest = [h for h, p in opened if p == tcp_port and h not in out]
    for host, ok in zip(rest, await asyncio.gather(*(raw_ping(h, tcp_port) for h in rest))):
        if ok:
            out[host] = {"host": host, "url": "", "name": "Kodi", "locked": False}
    return list(out.values())


async def reaches(cfg, http):
    """O Kodi consegue listar a pasta de downloads?"""
    try:
        await rpc(cfg, http, "Files.GetDirectory", {"directory": base_url(cfg, True) + "/media/", "media": "files"})
        return True
    except RuntimeError:
        return False


async def shortcut(cfg, http):
    """Atalho nos Favoritos. AddFavourite apaga se já existir, então confere antes."""
    url = base_url(cfg, True) + "/media/"
    have = await rpc(cfg, http, "Favourites.GetFavourites", {"properties": ["window", "windowparameter"]})
    if any(url in str(f.get("windowparameter")) for f in have.get("favourites") or []):
        return False
    await rpc(cfg, http, "Favourites.AddFavourite", {"title": "omatorrent", "type": "window", "window": "videos", "windowparameter": url})
    return True
