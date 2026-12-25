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

Em outras distros com systemd basta o `./install.sh`. O serviço roda com o seu usuário; senha, pasta e porta ficam em `~/.config/omatorrent/env`. Depois abra `http://localhost:8787`.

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
| PeerTube | Já vem ligado. Vídeos independentes de centenas de servidores, inclusive brasileiros, com idioma e legendas informados pelo autor. |
| EduPlay (RNP) | Já vem ligada. Vídeos de universidades brasileiras, só os que a instituição liberou para download. Muitos têm legenda automática em português. |
| Podcasts | Já vêm Rádio Senado, Rádio USP e Podcast Unesp. Área 3 para adicionar o RSS de qualquer outro. |
| Addons do Stremio | Área 3, cole a URL do `manifest.json`. Cinemeta (catálogo) e OpenSubtitles v3 (legendas) já vêm instalados. |
| Trackers | Área 3, via Jackett ou Prowlarr, que mantêm os adaptadores de cada site. No Jackett um endereço cobre todos; no Prowlarr é um por indexador (`http://localhost:9696/1/api`). |
| Magnet ou `.torrent` | Cole no campo de busca ou arraste o arquivo para a janela. |

A tela inicial traz **acervos brasileiros**: 35 filmes de 1913 a 1950 em domínio público, audiolivros do LibriVox, o Acervo da Música Brasileira e selos com licença Creative Commons. **Rádios públicas e podcasts** lista os episódios recentes.

O filtro **ordem** classifica por avaliação (notas do Internet Archive e curtidas do PeerTube, ponderadas pela quantidade) ou por popularidade. Fontes sem avaliação ficam no fim.

Tela Brasil, Spcine Play, Sesc Digital e Itaú Cultural Play são boas opções gratuitas de cinema nacional, mas só funcionam no site ou app delas.

EduPlay e podcasts são baixados por HTTP, sem torrent, com pausa e retomada. O limite de download vale separadamente para HTTP e para torrents.

Addons que devolvem link direto em vez de torrent só tocam no Kodi; não são baixados.

## Aplicativo

O omatorrent é um webapp instalável. No Chrome, Chromium, Edge ou Brave, use o botão **instalar** da área 4. Ele abre em janela própria, pode receber links `magnet:` e arquivos `.torrent`, e segue o tema escolhido.

Navegadores só instalam por HTTPS ou em `localhost`. Para instalar no celular, publique o endereço dentro da sua rede [Tailscale](https://tailscale.com/kb/1312/serve) e abra o `https://….ts.net` que ele mostrar:

```bash
tailscale serve --bg 8787
```

No iPhone, use Compartilhar > Adicionar à Tela de Início. O aplicativo é a interface: o computador com o omatorrent precisa estar ligado.

## Idiomas

Antes do download, o idioma é deduzido do nome e da descrição do release: "Dublado", "iTA-ENG", "Eng Subs", linhas "🔊 / 💬" e bandeiras. São 41 idiomas. É um palpite, por isso:

- **provável** marca o português deduzido do contexto, como "Dual Áudio" sem dizer quais línguas;
- **?** ou **multi** indica que o nome não informa; a opção "incluir sem idioma informado" mostra ou esconde esses.

Logo no começo do download, o `ffprobe` lê as faixas reais do arquivo e a área 2 mostra os idiomas verdadeiros. Se nenhum for o do filtro de áudio, aparece um aviso, a tempo de cancelar. Arquivos sem idioma marcado nas faixas continuam sem resposta.

Legendas nos idiomas marcados na área 4 são baixadas junto com o vídeo quando você escolhe o filme ou episódio pela lista de títulos, e salvas ao lado dele com o nome que o Kodi reconhece.

## Kodi

1. **Navegar:** Vídeos > Arquivos > Adicionar vídeos, com o endereço mostrado na área 4 (`http://IP:8787/media/`). Se houver senha, use `http://kodi:SENHA@IP:8787/media/`.
2. **Mandar tocar daqui:** no Kodi, ative Ajustes > Serviços > Controle > Permitir controle remoto via HTTP. Depois informe o endereço do Kodi na área 4.

Dá para assistir enquanto baixa: as peças do trecho em reprodução têm prioridade, inclusive ao avançar.

## Teclado

`1`–`4` áreas, `/` buscar, `j` `k` mover, `h` `l` trocar de janela, `Enter` abrir, `p` tocar no Kodi, `espaço` pausar, `x` remover, `Ctrl+K` menu.

## Limites conhecidos

- A EduPlay não informa o idioma falado; o português aparece como **provável**.
- Baixar do Internet Archive, da EduPlay e do PeerTube depende da velocidade do servidor de cada item, e alguns são lentos.
- O Archive às vezes altera arquivos auxiliares depois de criar o torrent. Nesse caso o omatorrent completa o vídeo por HTTP e confere o arquivo inteiro com o MD5 publicado.

## Segurança

Sem `OMAT_PASSWORD`, qualquer aparelho da rede pode ver os arquivos e controlar os downloads. Não exponha a porta à internet: o tráfego é HTTP sem criptografia. Para acesso de fora, use uma VPN como Tailscale.

Torrent também envia dados a outras pessoas, e seu IP fica visível para elas. Baixe e compartilhe apenas o que a licença ou a lei do seu país permite.

## Desenvolvimento

```bash
.venv/bin/python -m unittest discover -s tests
```

Os testes sobem addon, indexador e seed falsos na própria máquina, sem usar a internet. Variáveis: `OMAT_HOST`, `OMAT_PORT`, `OMAT_BT_PORT`, `OMAT_USER`, `OMAT_PASSWORD`, `OMAT_DOWNLOADS`, `OMAT_CONFIG_DIR`.
