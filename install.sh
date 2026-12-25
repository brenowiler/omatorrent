#!/usr/bin/env bash
# Instala o omatorrent como serviço do usuário (systemd). Rode de novo para atualizar.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

if [[ ! -x .venv/bin/python ]]; then
  # Aproveita a libtorrent da distro, quando existir.
  python3 -m venv --system-site-packages .venv
fi
if ! .venv/bin/python -c 'import libtorrent, aiohttp' 2>/dev/null; then
  .venv/bin/python -m pip install -r requirements.txt || {
    echo "Sem pacote pronto da libtorrent para este Python. No Arch/Omarchy: sudo pacman -S libtorrent-rasterbar python-aiohttp" >&2
    exit 1
  }
fi

# Reconhecimento da fala, opcional: sem ele o idioma vem só do nome e das etiquetas do arquivo.
if ! .venv/bin/python -c 'import faster_whisper' 2>/dev/null; then
  .venv/bin/python -m pip install -r requirements-voz.txt ||
    echo "Aviso: não consegui instalar o reconhecimento da fala; o resto funciona sem ele." >&2
fi
command -v ffmpeg >/dev/null || echo "Aviso: instale o ffmpeg para identificar idiomas (sudo pacman -S ffmpeg)." >&2

unit="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/omatorrent.service"
env="$HOME/.config/omatorrent/env"
mkdir -p "$(dirname "$unit")" "$(dirname "$env")"
if [[ ! -e $env ]]; then
  (umask 077; printf '#OMAT_PASSWORD=troque-esta-senha\n#OMAT_DOWNLOADS=%s/Videos/omatorrent\n#OMAT_PORT=8787\n' "$HOME" > "$env")
fi
cat > "$unit" <<UNIT
[Unit]
Description=omatorrent
After=network-online.target

[Service]
WorkingDirectory=$PWD
EnvironmentFile=-$env
Environment=PYTHONUNBUFFERED=1
ExecStart="$PWD/.venv/bin/python" -m omatorrent
Restart=on-failure
NoNewPrivileges=true

[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
systemctl --user enable omatorrent
systemctl --user restart omatorrent
echo "Pronto: http://localhost:8787  (senha, pasta e porta em $env)"
