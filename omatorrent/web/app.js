'use strict';
const $ = s => document.querySelector(s);
const THEMES = ['tokyo-night', 'catppuccin', 'catppuccin-latte', 'everforest', 'gruvbox', 'kanagawa', 'nord', 'rose-pine', 'matte-black', 'osaka-jade'];
const S = {space: 1, cfg: null, state: {torrents: [], down: 0, up: 0, free: 0}, found: null, title: null, meta: null, episode: null, streams: null, subs: null, busy: false, sel: null, ticket: 0};

// Todo texto externo entra por textContent; nada de innerHTML.
function el(tag, props = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === 'class') n.className = v;
    else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
    else if (k in n && k !== 'list') n[k] = v;
    else n.setAttribute(k, v);
  }
  n.append(...kids.flat().filter(k => k != null && k !== false));
  return n;
}
const put = (sel, ...kids) => $(sel).replaceChildren(...kids.flat().filter(Boolean));

async function api(path, body) {
  const r = await fetch('/api/' + path, body === undefined ? {} : {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  const d = await r.json().catch(() => ({error: `HTTP ${r.status}`}));
  if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
  return d;
}
let toastTimer;
function toast(msg, err) {
  const t = $('#toast');
  t.textContent = msg;
  t.className = 'on' + (err ? ' err' : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.className = '', err ? 7000 : 3500);
}
const run = fn => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message, true); } };

function size(n) {
  if (!n) return '';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'], i = Math.min(4, Math.floor(Math.log2(n) / 10));
  return (n / 1024 ** i).toFixed(i > 2 ? 1 : 0).replace('.', ',') + ' ' + u[i];
}
const langName = c => S.cfg.languages[c] || c;
const poster = url => /^https?:/.test(url) ? url : '';

// ---------- busca ----------
// pt-BR e pt se equivalem no filtro: muitos releases dizem só "Portuguese".
const same = (list, want) => list.some(l => l === want || (l.startsWith('pt') && want.startsWith('pt')));
function visible(items) {
  const a = $('#f-audio').value, s = $('#f-subs').value, loose = $('#f-unknown').checked;
  const pass = (list, want, multi) => !want || same(list, want) || (loose && (!list.length || multi));
  // Legendas externas (addons) cobrem qualquer release do título escolhido.
  const external = s && S.subs && same(S.subs.map(x => x.lang), s);
  const score = r => (a && same(r.audio, a) ? 2 : 0) + (s && same(r.subs, s) ? 1 : 0);
  return items.filter(r => pass(r.audio, a, r.multi) && (external || pass(r.subs, s, r.multi)))
    .map((r, i) => [score(r), i, r]).sort((x, y) => y[0] - x[0] || x[1] - y[1]).map(x => x[2]);
}

function releaseRow(r) {
  return el('button', {class: 'row', onclick: run(() => r.direct ? play({id: r.id}) : download(r))},
    el('span', {class: 't'}, r.name),
    el('span', {class: 'm'},
      el('span', {}, r.source), r.quality && el('span', {}, r.quality), r.size ? el('span', {}, size(r.size)) : null,
      r.seeds != null && el('span', {class: r.seeds ? 'ok' : 'bad'}, `${r.seeds} seeds`), r.webseed && el('span', {class: 'ok'}, 'servidor direto'),
      el('span', {class: r.audio.length ? 'tag' : ''}, 'áudio ' + (r.audio.map(langName).join(', ') || (r.multi ? 'multi' : '?')) + (r.guess ? ' (provável)' : '')),
      r.subs.length ? el('span', {class: 'tag sub'}, 'leg. ' + r.subs.map(langName).join(', ')) : null,
      r.direct && el('span', {class: 'warn'}, 'link direto: toca no Kodi')));
}
function releaseList(items, empty) {
  const shown = visible(items), hidden = items.length - shown.length;
  return [...shown.slice(0, 200).map(releaseRow),
    !shown.length && el('p', {class: 'dim'}, empty),
    hidden ? el('p', {class: 'dim'}, `${hidden} fora do filtro de idioma.`) : null];
}
const errorList = list => (list || []).map(e => el('p', {class: 'warn'}, '! ' + e));

function renderResults() {
  if (S.busy) return put('#results', el('p', {class: 'dim'}, 'buscando em todas as fontes…'));
  if (!S.found) {
    return put('#results', el('p', {class: 'dim'}, 'Digite e tecle Enter. Também aceita um link magnet ou .torrent; arquivos .torrent podem ser arrastados para cá.'),
      !S.cfg.torznab.length && el('p', {class: 'dim'}, 'Por enquanto só o Internet Archive está ligado como fonte de torrents. Conecte Jackett ou Prowlarr na área 3 para buscar nos seus trackers.'));
  }
  const {titles, releases, errors} = S.found;
  put('#results', errorList(errors),
    titles.length ? el('h3', {}, 'títulos') : null,
    titles.length ? el('div', {class: 'titles'}, titles.slice(0, 24).map(t => el('button', {class: 'card nav' + (S.title === t ? ' on' : ''), onclick: run(() => openTitle(t))},
      poster(t.poster) ? el('img', {src: poster(t.poster), alt: '', loading: 'lazy', referrerPolicy: 'no-referrer', onerror: e => e.target.replaceWith(el('div', {class: 'noimg'}, 'sem capa'))}) : el('div', {class: 'noimg'}, 'sem capa'),
      el('span', {}, t.name, el('small', {}, `${t.year} ${t.type === 'series' ? 'série' : 'filme'}`))))) : null,
    el('h3', {}, 'torrents'), releaseList(releases, 'Nenhum torrent com estes filtros.'));
}

const search = run(async () => {
  const q = $('#q').value.trim();
  if (!q) return;
  if (/^(magnet:|https?:\/\/)/.test(q)) {
    const {key} = await api('torrents', {magnet: q});
    $('#q').value = '';
    return added(key);
  }
  const ticket = ++S.ticket;
  Object.assign(S, {busy: true, title: null, meta: null, streams: null, subs: null, episode: null});
  renderResults(); renderDetail();
  try {
    const found = await api('search?' + new URLSearchParams({q, type: $('#f-type').value, audio: $('#f-audio').value, subs: $('#f-subs').value}));
    if (ticket === S.ticket) S.found = found;
  } finally {
    if (ticket === S.ticket) { S.busy = false; renderResults(); }
  }
});

async function openTitle(t) {
  Object.assign(S, {title: t, meta: null, streams: null, subs: null, episode: null});
  renderResults(); renderDetail();
  $('#w-detail').scrollIntoView({block: 'nearest'});
  const meta = await api('meta?' + new URLSearchParams({type: t.type, id: t.id})).catch(() => ({}));
  if (S.title !== t) return;
  S.meta = meta;
  renderDetail();
  if (t.type === 'movie') await loadStreams(t.id);
}
async function loadStreams(id, ep) {
  const t = S.title;
  Object.assign(S, {episode: ep || null, streams: 'busy', subs: null});
  renderDetail();
  const at = {type: t.type, id};
  const [streams, subs] = await Promise.all([
    api('streams?' + new URLSearchParams({...at, name: t.name, year: t.year, ...(ep && {season: ep.season, episode: ep.episode})})).catch(e => ({releases: [], errors: [e.message]})),
    api('subtitles?' + new URLSearchParams(at)).catch(() => ({subs: []}))]);
  if (S.title !== t || S.episode !== (ep || null)) return;
  S.streams = streams; S.subs = subs.subs;
  renderDetail();
}

function renderDetail() {
  const t = S.title, m = S.meta || {};
  if (!t) return put('#detail', el('p', {class: 'dim'}, 'Escolha um título para ver episódios, torrents e legendas disponíveis.'));
  const out = [el('div', {class: 'head'},
    poster(t.poster) && el('img', {src: poster(t.poster), alt: '', referrerPolicy: 'no-referrer', onerror: e => e.target.remove()}),
    el('div', {}, el('h2', {}, t.name), el('p', {class: 'dim'}, [t.year, m.runtime, m.rating && `IMDb ${m.rating}`, (m.genres || []).slice(0, 3).join(', ')].filter(Boolean).join(' · ')),
      m.description && el('p', {}, m.description)))];
  if (t.type === 'series' && !S.episode) {
    if (!S.meta) out.push(el('p', {class: 'dim'}, 'carregando episódios…'));
    const seasons = Map.groupBy ? Map.groupBy(m.videos || [], v => v.season) : (m.videos || []).reduce((a, v) => a.set(v.season, [...(a.get(v.season) || []), v]), new Map());
    for (const [n, eps] of [...seasons].sort((a, b) => (a[0] || 999) - (b[0] || 999))) {
      out.push(el('details', {open: n === 1 || seasons.size === 1}, el('summary', {}, n ? `temporada ${n}` : 'especiais'),
        eps.map(v => el('button', {class: 'row', onclick: run(() => loadStreams(v.id, v))}, `${String(v.episode).padStart(2, '0')}  ${v.name}`))));
    }
  } else {
    if (S.episode) out.push(el('div', {class: 'acts'}, el('button', {onclick: () => { S.episode = S.streams = S.subs = null; renderDetail(); }}, '← episódios'), el('span', {}, `T${S.episode.season} E${S.episode.episode}  ${S.episode.name}`)));
    if (S.subs) {
      const count = {};
      S.subs.forEach(s => count[s.lang] = (count[s.lang] || 0) + 1);
      const want = S.cfg.sub_langs, has = want.filter(l => count[l]);
      out.push(el('h3', {}, 'legendas'), el('p', {},
        has.length ? el('span', {class: 'ok'}, `${has.map(l => `${langName(l)} (${count[l]})`).join(', ')}: baixa junto com o vídeo. `) : el('span', {class: 'warn'}, `Nenhuma em ${want.map(langName).join(', ') || 'idioma escolhido'}. `),
        el('span', {class: 'dim'}, `${Object.keys(count).length} idiomas disponíveis.`)));
    }
    out.push(el('h3', {}, 'torrents'));
    if (S.streams === 'busy' || !S.streams) out.push(el('p', {class: 'dim'}, 'buscando…'));
    else out.push(...errorList(S.streams.errors), ...releaseList(S.streams.releases, 'Nada encontrado para este título. Adicione addons ou indexadores na área 3.'));
  }
  put('#detail', out);
}

async function download(r) {
  const t = S.streams?.releases?.includes(r) ? S.title : null;
  const {key} = await api('torrents', {id: r.id, media: t && {type: t.type, title: t.name, year: t.year, id: S.episode ? S.episode.id : t.id, season: S.episode?.season, episode: S.episode?.episode}});
  await added(key);
}
async function added(key) {
  S.sel = key;
  toast('Adicionado aos downloads.');
  await refresh();
}
async function play(body) {
  await api('kodi/play', body);
  toast('Enviado para o Kodi.');
}

// ---------- downloads ----------
const COLORS = {erro: 'bad', pausado: 'warn', semeando: 'ok'};
function torrentRow(t, mini) {
  return el('button', {class: 'row' + (!mini && S.sel === t.key ? ' on' : ''), 'data-key': t.key, onclick: () => { S.sel = t.key; go(2); renderDownloads(); }},
    el('span', {class: 't'}, t.title && !mini ? `${t.title}  ` : '', el('span', {class: t.title && !mini ? 'dim' : ''}, t.name)),
    el('div', {class: 'meter' + (t.progress >= 1 ? ' done' : '')}, el('i', {style: `width:${(t.progress * 100).toFixed(1)}%`})),
    el('span', {class: 'm'}, el('span', {class: COLORS[t.state] || ''}, t.state), el('span', {}, `${Math.floor(t.progress * 100)}%`),
      t.size ? el('span', {}, size(t.size)) : null, t.down ? el('span', {}, `↓ ${size(t.down)}/s`) : null, t.up ? el('span', {}, `↑ ${size(t.up)}/s`) : null,
      !mini && el('span', {}, `${t.peers} peers`), !mini && t.tracks.some(x => x.type === 'audio' && x.lang) ? el('span', {class: 'tag'}, 'áudio ' + [...new Set(t.tracks.filter(x => x.type === 'audio' && x.lang).map(x => langName(x.lang)))].join(', ')) : null, !mini && t.subs.length ? el('span', {class: 'tag sub'}, 'leg. ' + t.subs.map(s => langName(s.lang)).join(', ')) : null));
}
function keepFocus(sel, draw) {
  const had = document.activeElement?.closest(sel) && document.activeElement;
  const id = had && [...$(sel).querySelectorAll('button,input')].indexOf(had), top = $(sel).scrollTop;
  draw();
  $(sel).scrollTop = top;
  if (had) $(sel).querySelectorAll('button,input')[id]?.focus({preventScroll: true});
}
function renderDownloads() {
  const list = S.state.torrents;
  if (!list.some(t => t.key === S.sel)) S.sel = list[0]?.key;
  keepFocus('#mini', () => put('#mini', list.length ? list.slice(0, 5).map(t => torrentRow(t, true)) : el('p', {class: 'dim'}, 'Nenhum download.')));
  keepFocus('#list', () => put('#list', list.length ? list.map(t => torrentRow(t)) : el('p', {class: 'dim'}, 'Nenhum download ainda. Busque algo na área 1.'),
    el('p', {class: 'dim'}, `${size(S.state.free) || '0 B'} livres em disco`)));
  const t = list.find(x => x.key === S.sel);
  keepFocus('#files', () => put('#files', t ? torrentDetail(t) : el('p', {class: 'dim'}, 'Selecione um download.')));
}
// Compara as faixas reais com o áudio que a pessoa filtra na busca.
function missing(t) {
  const want = S.cfg.audio, audio = t.tracks.filter(x => x.type === 'audio');
  return want && audio.length && audio.every(x => x.lang) && !same(audio.map(x => x.lang), want) ? el('p', {class: 'warn'}, `! Este arquivo não tem áudio em ${langName(want)}.`) : null;
}
function torrentDetail(t) {
  const act = (name, body = {}) => run(async () => { await api(`torrents/${t.key}/${name}`, body); await refresh(); });
  const tracks = kind => [...new Set(t.tracks.filter(x => x.type === kind).map(x => x.lang ? langName(x.lang) : 'sem idioma'))].join(', ');
  return [el('h2', {}, t.title || t.name), t.error && el('p', {class: 'bad'}, t.error),
    el('div', {class: 'acts'},
      el('button', {class: 'main', onclick: run(() => play({key: t.key}))}, 'reproduzir no Kodi'),
      t.state === 'pausado' || t.state === 'erro' ? el('button', {onclick: act('resume')}, 'retomar') : el('button', {onclick: act('pause')}, 'pausar'),
      el('button', {class: 'bad', onclick: () => removeMenu(t)}, 'remover')),
    !t.tracks.length && t.probing ? el('p', {class: 'dim'}, 'lendo os idiomas do arquivo…') : null, missing(t),
    t.tracks.length ? [el('h3', {}, 'faixas no arquivo'), el('p', {}, `áudio: ${tracks('audio') || 'nenhum'}`, el('br'), `legendas embutidas: ${tracks('subtitle') || 'nenhuma'}`)] : null,
    t.subs.length ? [el('h3', {}, 'legendas baixadas'), t.subs.map(s => el('p', {}, s.name))] : null,
    el('h3', {}, 'arquivos'), !t.files.length && el('p', {class: 'dim'}, 'buscando metadados nos peers…'),
    t.files.map(f => el('div', {class: 'line'},
      el('input', {type: 'checkbox', checked: f.wanted, 'aria-label': 'Baixar ' + f.path, onchange: e => act('files', {wanted: t.files.filter(x => x === f ? e.target.checked : x.wanted).map(x => x.index)})()}),
      el('div', {class: f.wanted ? '' : 'dim'}, f.path, el('div', {class: 'dim'}, `${size(f.size) || '0 B'}${f.wanted && f.size ? `  ${Math.floor(f.done / f.size * 100)}%` : ''}`)),
      f.media && f.wanted ? el('button', {onclick: run(() => play({key: t.key, file: f.index}))}, 'Kodi') : null))].flat(2);
}
function removeMenu(t) {
  openMenu([['Remover da lista e manter os arquivos', () => remove(t, false)], ['Remover e apagar os arquivos do disco', () => remove(t, true)], ['Cancelar', () => {}]], t.title || t.name);
}
const remove = run(async (t, files) => { await api(`torrents/${t.key}/remove`, {files}); toast('Removido.'); await refresh(); });

let refreshing = false;
async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try {
    S.state = await api('state');
    $('#speed').textContent = `↓ ${size(S.state.down) || '0'} ↑ ${size(S.state.up) || '0'}`;
    renderDownloads();
  } catch { $('#speed').textContent = 'sem conexão'; }
  refreshing = false;
}

// ---------- fontes ----------
const field = (label, props) => el('label', {}, label, el(props.rows ? 'textarea' : 'input', props));
function form(button, fields, submit) {
  return el('form', {class: 'form', onsubmit: run(async e => {
    e.preventDefault();
    const b = e.submitter || e.target.querySelector('button');
    b.disabled = true;
    try { await submit(Object.fromEntries(new FormData(e.target)), e.target); } finally { b.disabled = false; }
  })}, fields, el('button', {class: 'main'}, button));
}
async function save(path, body, msg) {
  S.cfg = await api(path, body);
  renderConfig();
  toast(msg || 'Salvo.');
}
const removable = (name, sub, path, n, cls = 'dim') => el('div', {class: 'line'}, el('div', {}, name, el('div', {class: cls}, sub)),
  el('button', {class: 'bad', onclick: run(() => save(path, {remove: n}, 'Removido.')), 'aria-label': 'Remover ' + name}, 'remover'));

function renderConfig() {
  const c = S.cfg;
  document.documentElement.dataset.theme = c.theme;
  put('#addons', el('p', {class: 'dim'}, 'Cole a URL do manifesto de qualquer addon do Stremio. Links stremio:// também servem.'),
    form('instalar addon', [field('URL do manifest.json', {name: 'url', required: true, placeholder: 'https://…/manifest.json'})], d => save('addons', d, 'Addon instalado.')),
    c.addons.map(a => removable(a.name, a.error ? `${a.host}: ${a.error}` : `${a.host}  fornece ${a.resources.join(', ')}`, 'addons', a.n, a.error ? 'bad' : 'dim')));
  put('#indexers', el('h3', {}, 'indexadores (torznab)'),
    el('p', {class: 'dim'}, 'O Jackett e o Prowlarr traduzem centenas de trackers, públicos e privados. No Jackett, um endereço só cobre todos os que você configurou:'),
    el('p', {}, el('code', {}, 'http://localhost:9117/api/v2.0/indexers/all/results/torznab/api')),
    form('testar e adicionar', [field('Nome', {name: 'name', placeholder: 'Jackett'}), field('Endereço torznab', {name: 'url', required: true}), field('Chave de API', {name: 'key', type: 'password', autocomplete: 'off'})], d => save('torznab', d, 'Indexador adicionado.')),
    c.torznab.map(t => removable(t.name, t.host, 'torznab', t.n)),
    el('label', {class: 'line'}, el('input', {type: 'checkbox', checked: c.archive, onchange: run(e => save('settings', {archive: e.target.checked}))}), el('div', {}, 'Internet Archive', el('div', {class: 'dim'}, 'acervo livre e em domínio público, sem configuração'))),
    el('h3', {}, 'trackers de anúncio'), el('p', {class: 'dim'}, 'Somados a links magnet para achar mais peers. Nunca são usados em arquivos .torrent.'),
    form('salvar trackers', [field('Um por linha', {name: 'trackers', rows: 7, value: c.trackers.join('\n')})], d => save('settings', {trackers: d.trackers.split('\n')})));
  put('#kodi', el('h3', {}, 'ver os arquivos no Kodi'), el('p', {}, 'Em Vídeos, Arquivos, Adicionar vídeos, digite este endereço:'), el('p', {}, el('code', {}, c.media_url)),
    el('p', {class: 'dim'}, c.protected ? `Usuário ${c.auth_user} e a senha definida em OMAT_PASSWORD.` : 'Sem senha: qualquer aparelho da rede acessa. Defina OMAT_PASSWORD para proteger.'),
    el('h3', {}, 'controlar o Kodi daqui'), el('p', {class: 'dim'}, 'No Kodi, ative Ajustes, Serviços, Controle, Permitir controle remoto via HTTP.'),
    form('salvar e testar', [field('Endereço do Kodi', {name: 'url', value: c.kodi.url, placeholder: '192.168.0.20:8080'}), field('Usuário', {name: 'user', value: c.kodi.user, placeholder: 'kodi', autocomplete: 'off'}), field('Senha', {name: 'password', type: 'password', autocomplete: 'new-password', placeholder: c.kodi.has_password ? 'salva; deixe vazio para manter' : ''})],
      async d => { await save('settings', {kodi: d}); if (d.url) { const k = await api('kodi/test', {}); toast(`Conectado: ${k.name} ${k.version}`); } }),
    el('div', {class: 'acts'}, el('button', {onclick: run(async () => { await api('kodi/scan', {}); toast('O Kodi está atualizando a biblioteca.'); })}, 'atualizar biblioteca')),
    el('h3', {}, 'endereço público'), form('salvar endereço', [field('Só se o Kodi não alcança o endereço acima (Docker, proxy, Tailscale)', {name: 'public_url', value: c.public_url, placeholder: 'http://192.168.0.10:8787'})], d => save('settings', d)));
  put('#settings', el('h3', {}, 'tema'), el('div', {class: 'acts'}, THEMES.map(t => el('button', {class: t === c.theme ? 'main' : '', onclick: run(() => save('settings', {theme: t}, t))}, t))),
    el('h3', {}, 'legendas automáticas'), el('p', {class: 'dim'}, 'Baixadas junto com filmes e séries escolhidos pela lista de títulos.'),
    el('div', {class: 'checks'}, Object.entries(c.languages).map(([k, v]) => el('label', {}, el('input', {type: 'checkbox', checked: c.sub_langs.includes(k), onchange: run(e => save('settings', {sub_langs: e.target.checked ? [...c.sub_langs, k] : c.sub_langs.filter(x => x !== k)}))}), v))),
    el('h3', {}, 'limites'), form('salvar limites', [field('Download em KB/s (0 = livre)', {name: 'down_kib', type: 'number', min: 0, value: c.down_kib}), field('Upload em KB/s (0 = livre)', {name: 'up_kib', type: 'number', min: 0, value: c.up_kib}), field('Parar de semear na proporção (0 = nunca)', {name: 'ratio', type: 'number', min: 0, step: 0.1, value: c.ratio})], d => save('settings', d)),
    el('h3', {}, 'pasta de downloads'), el('p', {}, el('code', {}, c.downloads)));
}

// ---------- menu, atalhos, navegação ----------
const HINTS = {1: '/ buscar · j k mover · h l janela · Enter baixar', 2: 'j k mover · p Kodi · espaço pausar · x remover', 3: '', 4: ''};
function go(n) {
  S.space = n;
  document.querySelectorAll('.space').forEach((s, i) => s.classList.toggle('on', i + 1 === n));
  document.querySelectorAll('#spaces button').forEach((b, i) => { b.classList.toggle('on', i + 1 === n); b.ariaCurrent = i + 1 === n ? 'page' : null; });
  $('#hints').textContent = [HINTS[n], '1–4 áreas', 'Ctrl+K menu'].filter(Boolean).join('  ·  ');
}
let menuItems = [];
function drawMenu() {
  const q = $('#menu-q').value.toLowerCase();
  put('#menu-list', menuItems.filter(([n]) => n.toLowerCase().includes(q)).map(([n, fn], i) => el('button', {class: 'row' + (i ? '' : ' on'), onclick: () => { $('#menu').close(); fn(); }}, n)));
}
function openMenu(items, hint) {
  menuItems = items;
  $('#menu-q').value = '';
  $('#menu-q').placeholder = hint || 'ir para…';
  drawMenu();
  if (!$('#menu').open) $('#menu').showModal();
  $('#menu-q').focus();
}
const mainMenu = () => openMenu([['Buscar', () => { go(1); $('#q').focus(); }], ['Downloads', () => go(2)], ['Fontes: addons e indexadores', () => go(3)], ['Kodi e ajustes', () => go(4)],
  ['Atualizar biblioteca do Kodi', run(async () => { await api('kodi/scan', {}); toast('O Kodi está atualizando a biblioteca.'); })],
  ...THEMES.map(t => [`Tema: ${t}`, run(() => save('settings', {theme: t}, t))])]);

function move(root, step) {
  const items = [...root.querySelectorAll('.row,.card')].filter(x => x.offsetParent);
  const at = items.indexOf(document.activeElement);
  const next = items[at < 0 ? 0 : Math.max(0, Math.min(items.length - 1, at + step))];
  next?.focus();
  next?.scrollIntoView({block: 'nearest'});
}
$('#menu-q').addEventListener('input', drawMenu);
$('#menu').addEventListener('keydown', e => {
  const rows = [...$('#menu-list').children], at = rows.findIndex(r => r.classList.contains('on'));
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault();
    const n = Math.max(0, Math.min(rows.length - 1, at + (e.key === 'ArrowDown' ? 1 : -1)));
    rows.forEach((r, i) => r.classList.toggle('on', i === n));
    rows[n]?.scrollIntoView({block: 'nearest'});
  } else if (e.key === 'Enter' && e.target.id === 'menu-q') { e.preventDefault(); rows[at]?.click(); }
});
document.addEventListener('keydown', e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); return mainMenu(); }
  if ($('#menu').open || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.target.matches('input:not([type=checkbox]),textarea,select')) {
    if (e.key === 'Escape') { e.preventDefault(); e.target.blur(); }
    if (e.target.id === 'q' && e.key === 'ArrowDown') { e.preventDefault(); move($('#results'), 0); }
    return;
  }
  const t = S.state.torrents.find(x => x.key === (S.space === 2 && document.activeElement?.dataset.key || S.sel));
  if (/^[1-4]$/.test(e.key)) go(+e.key);
  else if (e.key === '/') { e.preventDefault(); go(1); $('#q').focus(); $('#q').select(); }
  else if (['j', 'k', 'ArrowDown', 'ArrowUp'].includes(e.key)) {
    e.preventDefault();
    const root = document.activeElement?.closest('.win') || document.querySelector('.space.on .win');
    move(root, e.key === 'j' || e.key === 'ArrowDown' ? 1 : -1);
  } else if (['h', 'l'].includes(e.key)) {
    const wins = [...document.querySelectorAll('.space.on .win')], at = wins.indexOf(document.activeElement?.closest('.win'));
    const w = wins[Math.max(0, Math.min(wins.length - 1, at + (e.key === 'l' ? 1 : -1)))];
    if (w) move(w, 0);
  } else if (S.space === 2 && t) {
    if (e.key === 'p') run(() => play({key: t.key}))();
    else if (e.key === 'x') { e.preventDefault(); removeMenu(t); }
    else if (e.key === ' ' && !e.target.matches('input')) { e.preventDefault(); run(async () => { await api(`torrents/${t.key}/${t.state === 'pausado' ? 'resume' : 'pause'}`, {}); await refresh(); })(); }
  }
});
$('#search').addEventListener('submit', e => { e.preventDefault(); search(); });
for (const id of ['#f-audio', '#f-subs', '#f-unknown']) $(id).addEventListener('change', run(async () => {
  renderResults(); renderDetail();
  if (id !== '#f-unknown') S.cfg = await api('settings', {audio: $('#f-audio').value, subs: $('#f-subs').value});
}));
// O idioma também entra na consulta às fontes, então refaz a busca.
for (const id of ['#f-type', '#f-audio']) $(id).addEventListener('change', () => { if (S.found) search(); });
document.querySelectorAll('#spaces button').forEach(b => b.addEventListener('click', () => go(+b.dataset.space)));
$('#menu-btn').addEventListener('click', mainMenu);
document.addEventListener('dragover', e => e.preventDefault());
document.addEventListener('drop', run(async e => {
  e.preventDefault();
  for (const f of e.dataTransfer.files) {
    const data = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result.split(',')[1]); r.onerror = no; r.readAsDataURL(f); });
    await added((await api('torrents', {torrent: data})).key);
  }
}));
const tick = () => $('#clock').textContent = new Date().toLocaleString('pt-BR', {weekday: 'long', hour: '2-digit', minute: '2-digit'});

run(async () => {
  tick(); setInterval(tick, 10000); go(1);
  S.cfg = await api('settings');
  for (const [id, k] of [['#f-audio', 'audio'], ['#f-subs', 'subs']]) {
    put(id, el('option', {value: ''}, 'qualquer'), Object.entries(S.cfg.languages).map(([v, n]) => el('option', {value: v}, n)));
    $(id).value = S.cfg[k];
  }
  renderConfig(); renderResults(); renderDetail();
  await refresh();
  setInterval(() => document.hidden || refresh(), 1500);
  if (innerWidth > 900) $('#q').focus();
})();
