"""Configuração persistente (JSON) e variáveis de ambiente."""
import json
import os
from pathlib import Path

from .collections import FEEDS

# Fontes compartilhadas pelo repositório, usadas na primeira execução (ver share.py).
SOURCES = Path(__file__).parent.parent / "fontes.json"

# Trackers públicos de anúncio: ajudam magnets a achar peers. Não são usados em
# arquivos .torrent, para nunca vazar um torrent de tracker privado.
TRACKERS = [
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.demonii.com:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://explodie.org:6969/announce",
]

DEFAULTS = {
    "theme": "tokyo-night",
    "audio": "",
    "subs": "pt-BR",
    "sub_langs": ["pt-BR"],  # legendas baixadas automaticamente
    "archive": True,
    "peertube": True,
    "eduplay": True,
    "auto_check": "all",  # idioma dos resultados: all, direct (sem torrents) ou off
    "podcasts": FEEDS,  # endereços RSS
    "addons": [
        "https://v3-cinemeta.strem.io/manifest.json",
        "https://opensubtitles-v3.strem.io/manifest.json",
    ],
    "torznab": [],  # {"name", "url", "key"}
    "trackers": TRACKERS,
    "tracker_list": "best",  # ngosang/trackerslist, atualizada todo dia: best, all ou off
    "down_kib": 0,
    "up_kib": 0,
    "ratio": 1.0,  # para de semear ao atingir; 0 = sem limite
    "kodi": {"url": "", "user": "", "password": ""},
    "public_url": "",
}


def write_private(path: Path, data: bytes):
    """Grava de forma atômica e legível só pelo dono."""
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


class Config:
    def __init__(self, env=os.environ):
        home = Path.home()
        self.dir = Path(env.get("OMAT_CONFIG_DIR") or home / ".config/omatorrent")
        self.downloads = Path(env.get("OMAT_DOWNLOADS") or home / "Videos/omatorrent").resolve()
        self.host = env.get("OMAT_HOST") or "0.0.0.0"
        self.port = int(env.get("OMAT_PORT") or 8787)
        self.bt_port = int(env.get("OMAT_BT_PORT") or 6881)
        self.user = env.get("OMAT_USER") or "kodi"
        self.password = env.get("OMAT_PASSWORD") or ""
        self.state = self.dir / "torrents"
        self.state.mkdir(parents=True, exist_ok=True)
        self.downloads.mkdir(parents=True, exist_ok=True)
        self.file = self.dir / "config.json"
        saved = json.loads(self.file.read_text()) if self.file.exists() else {}
        self.listed = []  # trackers da lista automática (ver trackers.py)
        self.data = {**json.loads(json.dumps(DEFAULTS)), **saved}
        if not saved and SOURCES.is_file():
            from .share import merge
            try:
                self.data |= merge(self.data, json.loads(SOURCES.read_text(encoding="utf-8")))
            except (OSError, ValueError, TypeError) as e:
                print(f"não consegui ler {SOURCES.name}: {e}")

    def __getitem__(self, key):
        return self.data[key]

    def announce(self):
        """Trackers do usuário e os da lista automática."""
        return list(dict.fromkeys([*self.data["trackers"], *self.listed]))

    def update(self, **values):
        self.data.update(values)
        write_private(self.file, json.dumps(self.data, indent=2, ensure_ascii=False).encode())
