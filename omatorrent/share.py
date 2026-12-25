"""Leva as fontes para um arquivo que pode ir a um repositório público, sem chaves nem endereços pessoais."""
import json
import re
from urllib.parse import urlsplit

from .collections import FEEDS


def shareable(url):
    """Falso se o endereço parece carregar credencial: consulta, usuário, configuração ou trecho aleatório."""
    parts = urlsplit(url)
    if parts.query or parts.fragment or parts.username or parts.password:
        return False
    if re.search(r"[=|%{},;]", parts.path):
        return False
    words = re.split(r"[/\-_.~]+", parts.path)
    return not any(len(w) >= 24 or len(w) >= 12 and re.search(r"\d", w) and re.search(r"[A-Za-z]", w) for w in words)


def export(cfg):
    """-> (dados, [o que ficou de fora])"""
    out, skipped = {}, []
    for kind in ("addons", "podcasts", "trackers"):
        out[kind] = [u for u in cfg[kind] if u in FEEDS or shareable(u)]
        skipped += [f"{kind}: {urlsplit(u).hostname}" for u in cfg[kind] if u not in out[kind]]
    out["torznab"] = [{"name": t["name"], "url": t["url"]} for t in cfg["torznab"] if shareable(t["url"])]
    skipped += [f"torznab: {t['name']}" for t in cfg["torznab"] if not shareable(t["url"])]
    return out, skipped


def dump(data):
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def merge(cfg, data):
    """Soma as fontes do arquivo às atuais, sem mexer nas chaves já salvas. -> valores para cfg.update"""
    if not isinstance(data, dict):
        raise ValueError("arquivo de fontes inválido")
    new = {}
    for kind, schemes in (("addons", ("http", "https")), ("podcasts", ("http", "https")), ("trackers", ("udp", "http", "https"))):
        urls = [u for u in data.get(kind) or [] if isinstance(u, str) and urlsplit(u).scheme in schemes and urlsplit(u).hostname]
        new[kind] = list(dict.fromkeys([*cfg[kind], *urls]))[:100]
    have = {t["url"] for t in cfg["torznab"]}
    new["torznab"] = cfg["torznab"] + [
        {"name": str(t.get("name") or urlsplit(t["url"]).hostname)[:60], "url": t["url"], "key": ""}
        for t in data.get("torznab") or [] if isinstance(t, dict) and str(t.get("url")).startswith(("http://", "https://"))
        and t["url"] not in have]
    return new
