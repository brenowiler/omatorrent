"""Kodi: pasta HTTP navegável (fonte de mídia) e controle por JSON-RPC."""
import html
import ipaddress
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
