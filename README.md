# omatorrent

Busca e baixa vídeo e áudio por torrent, aceita addons do Stremio, filtra por idioma de áudio e legenda e entrega tudo ao Kodi da rede local. A interface web segue o visual do Omarchy: barra, janelas lado a lado, temas e teclado.

## Instalar

**Omarchy / Arch**

```bash
sudo pacman -S --needed libtorrent-rasterbar python-aiohttp ffmpeg
```

```bash
./install.sh
```

Em outras distros com systemd basta o `./install.sh`. O serviço roda com o seu usuário; senha, pasta e porta ficam em `~/.config/omatorrent/env`. Para abrir como aplicativo no Omarchy, use Install > Web App com `http://localhost:8787`.

**Docker**

```bash
mkdir -p config data jackett && docker compose up -d --build
```

Os contêineres usam o UID 1000. Se o seu for outro, ajuste o dono de `config` e `data`.

Com firewall ativo (o Omarchy usa ufw), libere a porta para a sua rede, trocando a faixa se preciso:

```bash
sudo ufw allow from 192.168.0.0/16 to any port 8787 proto tcp
```

## Fontes

| Fonte | Como ligar |
|---|---|
| Internet Archive | Já vem ligado. Acervo livre e em domínio público. |
| Addons do Stremio | Área 3, cole a URL do `manifest.json`. Cinemeta (catálogo) e OpenSubtitles v3 (legendas) já vêm instalados. |
| Trackers | Área 3, via Jackett ou Prowlarr, que mantêm os adaptadores de cada site. No Jackett um endereço cobre todos; no Prowlarr é um por indexador (`http://localhost:9696/1/api`). |
| Magnet ou `.torrent` | Cole no campo de busca ou arraste o arquivo para a janela. |

Addons que devolvem link direto (HTTP) em vez de torrent só tocam no Kodi; não são baixados.

## Idiomas

Antes do download, o idioma é deduzido do nome do release ("Dublado", "Dual Áudio POR ENG", bandeiras). É um palpite: por isso existe a opção "incluir sem idioma informado". Depois do download, o `ffprobe` mostra as faixas reais.

Legendas nos idiomas marcados na área 4 são baixadas junto com o vídeo quando você escolhe o filme ou episódio pela lista de títulos, e salvas ao lado dele com o nome que o Kodi reconhece.

## Kodi

1. **Navegar:** Vídeos > Arquivos > Adicionar vídeos, com o endereço mostrado na área 4 (`http://IP:8787/media/`). Se houver senha, use `http://kodi:SENHA@IP:8787/media/`.
2. **Mandar tocar daqui:** no Kodi, ative Ajustes > Serviços > Controle > Permitir controle remoto via HTTP. Depois informe o endereço do Kodi na área 4.

Dá para assistir enquanto baixa: as peças do trecho em reprodução têm prioridade, inclusive ao avançar.

## Teclado

`1`–`4` áreas, `/` buscar, `j` `k` mover, `h` `l` trocar de janela, `Enter` abrir, `p` tocar no Kodi, `espaço` pausar, `x` remover, `Ctrl+K` menu.

## Segurança

Sem `OMAT_PASSWORD`, qualquer aparelho da rede pode ver os arquivos e controlar os downloads. Não exponha a porta à internet: o tráfego é HTTP sem criptografia. Para acesso de fora, use uma VPN como Tailscale.

Torrent também envia dados a outras pessoas, e seu IP fica visível para elas. Baixe e compartilhe apenas o que a licença ou a lei do seu país permite.

## Desenvolvimento

```bash
.venv/bin/python -m unittest discover -s tests
```

Os testes sobem addon, indexador e seed falsos na própria máquina, sem usar a internet. Variáveis: `OMAT_HOST`, `OMAT_PORT`, `OMAT_BT_PORT`, `OMAT_USER`, `OMAT_PASSWORD`, `OMAT_DOWNLOADS`, `OMAT_CONFIG_DIR`.
