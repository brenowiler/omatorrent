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
  n.append(...kids.flat(Infinity).filter(k => k != null && k !== false));
  return n;
}
const put = (sel, ...kids) => $(sel).replaceChildren(...kids.flat().filter(Boolean));

async function api(path, body, signal) {
  const r = await fetch('/api/' + path, body === undefined ? {} : {signal, method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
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
const COUNTRY = {'pt-BR': 'BR', pt: 'BR PT', en: 'US', es: 'ES', fr: 'FR', it: 'IT', de: 'DE', ja: 'JP', ko: 'KR', zh: 'CN', ru: 'RU', uk: 'UA', pl: 'PL', nl: 'NL', sv: 'SE', tr: 'TR',
  ar: 'SA', he: 'IL', hi: 'IN', ro: 'RO', cs: 'CZ', sk: 'SK', hu: 'HU', el: 'GR', da: 'DK', fi: 'FI', no: 'NO', bg: 'BG', hr: 'HR', sr: 'RS', sl: 'SI', fa: 'IR', id: 'ID', ms: 'MY', th: 'TH', vi: 'VN', ta: 'IN', te: 'IN', ml: 'IN', bn: 'BD'};
// Bandeira com o nome do idioma ao passar o mouse. Sem país correspondente, mostra a sigla.
function flag(code, note = '') {
  const name = (code === 'pt' ? 'Português (do Brasil ou de Portugal)' : langName(code)) + note;
  const art = (COUNTRY[code] || '').split(' ').filter(Boolean).map(c => String.fromCodePoint(...[...c].map(x => x.charCodeAt(0) + 127397))).join('');
  return el('span', {class: 'flag', role: 'img', title: name, 'aria-label': name}, art || code.toUpperCase());
}
const flags = (codes, note) => [...new Set(codes)].map(c => flag(c, note));
const poster = url => /^https?:/.test(url) ? url : '';

// ---------- busca ----------
// pt-BR e pt se equivalem no filtro: muitos releases dizem só "Portuguese".
const same = (list, want) => list.some(l => l === want || (l.startsWith('pt') && want.startsWith('pt')));
// Média ponderada: uma única nota 5 não passa à frente de vinte notas 4,5.
const SORTS = {
  seeds: r => r.seeds ?? -1,
  rating: r => r.votes ? (3 * 3.5 + r.rating * r.votes) / (3 + r.votes) : 0,
  popularity: r => Math.log1p(r.popularity || 0) + Math.log1p((r.seeds || 0) * 50),
};
const count = n => new Intl.NumberFormat('pt-BR', {notation: 'compact'}).format(n);
// Ninguém enviando, ou link que não abre. Servidor direto não depende de seeds.
const dead = r => !!r.dead || (r.seeds === 0 && !hosted(r));
const visible = items => S.showDead ? pick(items) : pick(items).filter(r => !dead(r));
function pick(items) {
  if (items.kept) return items.kept;  // conferindo idiomas: a lista não pode pular sob o mouse
  const a = $('#f-audio').value, s = $('#f-subs').value, loose = $('#f-unknown').checked;
  const pass = (list, want, multi) => !want || same(list, want) || (loose && (!list.length || multi));
  // Legendas externas (addons) cobrem qualquer release do título escolhido.
  const external = s && S.subs && same(S.subs.map(x => x.lang), s);
  const score = r => (a && same(r.audio, a) ? 2 : 0) + (s && same(r.subs, s) ? 1 : 0);
  // Sem seeds para comparar (servidor direto, links), vale a relevância.
  const order = SORTS[$('#f-sort').value] || score;
  return items.filter(r => pass(r.audio, a, r.multi) && (external || pass(r.subs, s, r.multi)))
    .map((r, i) => [order(r), i, r]).sort((x, y) => y[0] - x[0] || score(y[2]) - score(x[2]) || x[1] - y[1]).map(x => x[2]);
}

// O nome não diz o idioma: dá para ler o próprio arquivo, e ouvir a fala se for preciso.
const unknown = r => !r.checked && (!r.audio.length || r.guess);
const redraw = () => { keepFocus('#results', renderResults); keepFocus('#detail', renderDetail); };
const keepOrder = () => { for (const l of [S.found?.releases, S.streams?.releases]) if (l && !l.kept) l.kept = visible(l); };
const freeOrder = () => { for (const l of [S.found?.releases, S.streams?.releases]) if (l) l.kept = null; };
async function check(r, signal) {
  if (r.checking) return;
  keepOrder();
  r.checking = true; r.failed = ''; redraw();
  try { Object.assign(r, await api('check', {id: r.id, auto: !!signal}, signal)); } catch (e) { if (!signal?.aborted) r.failed = e.message; }
  r.checking = false; redraw();
}
async function checkMany(items, signal) {
  const queue = [...items];
  await Promise.all([1, 2, 3].map(async () => { while (queue.length && !signal?.aborted) await check(queue.shift(), signal); }));
}
const hosted = r => r.webseed || r.hosted || r.direct;
const toCheck = items => visible(items).filter(r => unknown(r) && !r.failed && (hosted(r) || (S.cfg.auto_check === 'all' && r.seeds))).slice(0, 8);
// Uma lista nova encerra a conferência da anterior.
function stopChecks() { S.checks?.abort(); S.checks = new AbortController(); }
async function autoCheck(items) {
  const signal = S.checks.signal;
  if (items.length) {
    const found = await api('alive', {ids: items.map(r => r.id)}, signal).catch(() => ({}));
    if (signal.aborted) return;
    for (const r of items) Object.assign(r, found[r.id]);
    redraw();
  }
  if (S.cfg.auto_check !== 'off' && S.cfg.probe) checkMany(toCheck(items), signal);
}
function releaseRow(r) {
  const row = releaseButton(r);
  return !unknown(r) || dead(r) ? row : el('div', {class: 'pair'}, row,
    el('button', {disabled: !!r.checking, title: 'Descobre o idioma do áudio sem baixar tudo', onclick: () => check(r)}, r.checking ? 'ouvindo…' : 'idioma?'));
}
function releaseButton(r) {
  const want = $('#f-audio').value, off = r.checked && want && !same(r.audio, want);
  // Alguns addons mandam só a qualidade como nome.
  const at = S.episode ? `T${S.episode.season} E${S.episode.episode}  ${S.episode.name}` : S.title?.name;
  const bare = /^\W*(\d{3,4}p|4k|(full ?)?hd|sd)?\W*$/i.test(r.name) && at;
  return el('button', {class: 'row' + (off || dead(r) ? ' off' : ''), onclick: run(() => r.direct ? play({id: r.id}) : download(r))},
    el('span', {class: 't'}, (r.pack && S.episode) || bare ? at : r.name),
    r.pack && el('span', {class: 'm'}, `baixa só este episódio, de: ${r.name}`),
    el('span', {class: 'm'},
      el('span', {}, r.source), r.quality && el('span', {}, r.quality), r.size ? el('span', {}, (r.pack ? 'pacote de ' : '') + size(r.size)) : null,
      r.seeds != null && el('span', {class: r.seeds ? 'ok' : 'bad'}, `${r.seeds} seeds`), (r.webseed || r.hosted) && el('span', {class: 'ok'}, 'servidor direto'),
      r.votes ? el('span', {class: 'warn'}, `★ ${r.rating.toFixed(1).replace('.', ',')} (${r.votes})`) : null, r.popularity ? el('span', {}, `${count(r.popularity)} ${r.source === 'Internet Archive' ? 'downloads' : 'visualizações'}`) : null,
      el('span', {class: r.audio.length ? 'tag' : '', title: r.failed || ''}, 'áudio ', r.audio.length ? flags(r.audio, r.guess ? ': provável, pelo nome' : r.checked ? ': conferido no arquivo' : ': informado pela fonte') : r.checking ? 'identificando…' : r.silent ? 'sem fala' : r.failed ? 'não identificado' : r.multi ? 'multi' : '?', r.guess ? ' ?' : r.checked && !r.silent ? ' ✓' : ''),
      r.subs.length ? el('span', {class: 'tag sub'}, 'leg. ', flags(r.subs)) : null,
      r.dead ? el('span', {class: 'bad'}, 'link ' + r.dead) : r.direct && el('span', {class: r.up ? 'ok' : 'warn'}, r.up ? 'link no ar: toca no Kodi' : 'link direto: toca no Kodi')));
}
function releaseList(items, empty) {
  const shown = visible(items), all = pick(items), gone = all.filter(dead).length, hidden = items.length - all.length;
  const open = toCheck(items), busy = items.some(r => r.checking);
  return [open.length > 1 || busy ? el('div', {class: 'acts'}, el('button', {disabled: busy, onclick: () => checkMany(open, S.checks.signal)}, busy ? 'identificando idiomas…' : `identificar o idioma de ${open.length} resultados`)) : null,
    ...shown.slice(0, 200).map(releaseRow),
    !shown.length && el('p', {class: 'dim'}, gone ? 'O que encontrei não está mais disponível.' : empty),
    gone ? el('div', {class: 'acts'}, el('button', {onclick: () => { S.showDead = !S.showDead; redraw(); }}, S.showDead ? `esconder ${gone} sem seeds ou fora do ar` : `mostrar ${gone} sem seeds ou fora do ar`)) : null,
    hidden ? el('p', {class: 'dim'}, `${hidden} fora do filtro de idioma.`) : null];
}
const errorList = list => (list || []).map(e => el('p', {class: 'warn'}, '! ' + e));

function renderResults() {
  if (S.busy) return put('#results', el('p', {class: 'dim'}, 'buscando em todas as fontes…'));
  if (!S.found) {
    return put('#results', el('p', {class: 'dim'}, 'Digite e tecle Enter. Também aceita um link magnet ou .torrent; arquivos .torrent podem ser arrastados para cá.'),
      el('h3', {}, 'acervos brasileiros'), S.cfg.collections.map(c => el('button', {class: 'row', onclick: () => browse(c)}, el('span', {class: 't'}, c.name), el('span', {class: 'm'}, c.about))));
  }
  const {titles, releases, errors} = S.found;
  put('#results', errorList(errors),
    titles.length ? el('h3', {}, 'títulos') : null,
    titles.length ? el('div', {class: 'titles'}, titles.slice(0, 24).map(t => el('button', {class: 'card nav' + (S.title === t ? ' on' : ''), onclick: run(() => openTitle(t))},
      poster(t.poster) ? el('img', {src: poster(t.poster), alt: '', loading: 'lazy', referrerPolicy: 'no-referrer', onerror: e => e.target.replaceWith(el('div', {class: 'noimg'}, 'sem capa'))}) : el('div', {class: 'noimg'}, 'sem capa'),
      el('span', {}, t.name, el('small', {}, `${t.year} ${t.type === 'series' ? 'série' : 'filme'}`))))) : null,
    S.found.collection && el('button', {onclick: () => { S.found = null; renderResults(); }}, '← acervos'),
    el('h3', {}, S.found.collection || 'resultados'), releaseList(releases, 'Nada encontrado com estes filtros.'));
}

// Kodi: procura na rede local e já deixa configurado.
async function testKodi() {
  S.kodi = {...S.kodi, status: null};
  const k = await api('kodi/test', {});
  S.kodi.status = k; toast(`Conectado: ${k.name} ${k.version}`); drawFinder();
}
async function useKodi(f) {
  await save('settings', {kodi: {url: f.url, user: f.locked ? S.cfg.kodi.user || 'kodi' : '', password: ''}});
  if (f.locked && !S.cfg.kodi.has_password) { toast('Falta só a senha do Kodi.'); $('#kodi input[name=password]')?.focus(); } else await testKodi();
}
const findKodi = run(async () => {
  if (S.kodi?.busy) return;
  S.kodi = {busy: true}; drawFinder();
  try { S.kodi = await api('kodi/find', {}); } catch (e) { S.kodi = {found: [], error: e.message}; }
  drawFinder();
  const ready = (S.kodi.found || []).filter(f => f.url);
  if (!S.cfg.kodi.url && ready.length === 1) await useKodi(ready[0]);
});
const drawFinder = () => put('#kodi-find', kodiFinder().flat());
function kodiFinder() {
  const k = S.kodi || {}, s = k.status, c = S.cfg;
  return [el('h3', {}, 'kodi na sua rede'),
    c.kodi.url && el('p', {}, 'Em uso: ', el('code', {}, c.kodi.url)),
    s && el('p', {class: 'ok'}, `Conectado: ${s.name} ${s.version}.`),
    s && (s.reach ? el('p', {class: 'ok'}, 'O Kodi consegue abrir a sua pasta de downloads.') : el('p', {class: 'warn'}, '! O Kodi não conseguiu abrir a pasta de downloads. Se este computador tem firewall, libere a porta: ', el('code', {}, s.firewall))),
    k.error && el('p', {class: 'warn'}, '! ' + k.error),
    k.found && !k.found.length && !k.error && el('p', {class: 'warn'}, `Nenhum Kodi respondeu em ${k.network}. No Kodi, ative Ajustes, Serviços, Controle, Permitir controle remoto via HTTP, e procure de novo.`),
    (k.found || []).map(f => el('div', {class: 'line'}, el('div', {}, f.name, el('div', {class: 'dim'}, f.url ? f.url + (f.locked ? ' (pede senha)' : '') : `${f.host}: ative Permitir controle remoto via HTTP neste Kodi`)),
      f.url && f.url !== c.kodi.url ? el('button', {onclick: run(() => useKodi(f))}, 'usar este') : null)),
    el('div', {class: 'acts'}, el('button', {disabled: !!k.busy, onclick: findKodi}, k.busy ? 'procurando…' : 'procurar na rede'))];
}

const load = async (path, extra = {}) => {
  const ticket = ++S.ticket;
  stopChecks();
  Object.assign(S, {busy: true, title: null, meta: null, streams: null, subs: null, episode: null});
  renderResults(); renderDetail();
  try {
    const found = await api(path);
    if (ticket === S.ticket) S.found = {...found, ...extra};
  } finally {
    if (ticket === S.ticket) { S.busy = false; renderResults(); if (S.found) autoCheck(S.found.releases); }
  }
};
const browse = run(c => load('collection/' + c.id, {collection: c.name}));
const search = run(async () => {
  const q = $('#q').value.trim();
  if (!q) return;
  if (/^(magnet:|https?:\/\/)/.test(q)) {
    const {key} = await api('torrents', {magnet: q});
    $('#q').value = '';
    return added(key);
  }
  S.typed = q;
  await load('search?' + new URLSearchParams({q, type: $('#f-type').value, audio: $('#f-audio').value, subs: $('#f-subs').value}));
});

async function openTitle(t) {
  stopChecks();
  Object.assign(S, {title: t, meta: null, streams: null, subs: null, episode: null});
  renderResults(); renderDetail();
  $('#w-detail').scrollIntoView({block: innerWidth > 900 ? 'nearest' : 'start'});
  const meta = await api('meta?' + new URLSearchParams({type: t.type, id: t.id})).catch(() => ({}));
  if (S.title !== t) return;
  S.meta = meta;
  renderDetail();
  if (t.type === 'movie') await loadStreams(t.id);
}
async function loadStreams(id, ep) {
  const t = S.title;
  stopChecks();
  Object.assign(S, {episode: ep || null, streams: 'busy', subs: null});
  renderDetail();
  const at = {type: t.type, id};
  const [streams, subs] = await Promise.all([
    api('streams?' + new URLSearchParams({...at, name: t.name, year: t.year, audio: $('#f-audio').value, subs: $('#f-subs').value, typed: S.typed || '', ...(ep && {season: ep.season, episode: ep.episode})})).catch(e => ({releases: [], errors: [e.message]})),
    api('subtitles?' + new URLSearchParams(at)).catch(() => ({subs: []}))]);
  if (S.title !== t || S.episode !== (ep || null)) return;
  S.streams = streams; S.subs = subs.subs;
  renderDetail();
  autoCheck(streams.releases);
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
    else out.push(...errorList(S.streams.errors), ...releaseList(S.streams.releases, (S.episode ? 'Não encontrei este episódio.' : 'Nada encontrado para este título.') + ' Adicione addons ou indexadores na área 3.'));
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
const COLORS = {erro: 'bad', pausado: 'warn', semeando: 'ok', 'concluído': 'ok'};
function torrentRow(t, mini) {
  return el('button', {class: 'row' + (!mini && S.sel === t.key ? ' on' : ''), 'data-key': t.key, onclick: () => { S.sel = t.key; go(2); renderDownloads(); }},
    el('span', {class: 't'}, t.title && !mini ? `${t.title}  ` : '', el('span', {class: t.title && !mini ? 'dim' : ''}, t.name)),
    el('div', {class: 'meter' + (t.progress >= 1 ? ' done' : '')}, el('i', {style: `width:${(t.progress * 100).toFixed(1)}%`})),
    el('span', {class: 'm'}, el('span', {class: COLORS[t.state] || ''}, t.state), el('span', {}, `${Math.floor(t.progress * 100)}%`),
      t.size ? el('span', {}, size(t.size)) : null, t.down ? el('span', {}, `↓ ${size(t.down)}/s`) : null, t.up ? el('span', {}, `↑ ${size(t.up)}/s`) : null,
      !mini && !t.http && el('span', {}, `${t.peers} peers`), !t.http && t.state === 'baixando' && !t.peers && Date.now() / 1000 - t.added > 120 ? el('span', {class: 'bad'}, 'ninguém enviando') : null, !mini && t.tracks.some(x => x.type === 'audio' && x.lang) ? el('span', {class: 'tag'}, 'áudio ', flags(t.tracks.filter(x => x.type === 'audio' && x.lang).map(x => x.lang))) : null, !mini && t.subs.length ? el('span', {class: 'tag sub'}, 'leg. ', flags(t.subs.map(s => s.lang))) : null));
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
  const tracks = kind => {
    const of = t.tracks.filter(x => x.type === kind), named = of.filter(x => x.lang);
    const rest = new Set(of.filter(x => !x.lang).map(x => x.silent ? 'sem fala' : 'idioma não identificado'));
    return !of.length ? 'não há' : [flags(named.map(x => x.lang), named.some(x => x.heard) ? ': reconhecido pela fala' : ''), ' ', [...rest].join(', ')];
  };
  return [el('h2', {}, t.title || t.name), t.error && el('p', {class: 'bad'}, t.error),
    el('div', {class: 'acts'},
      el('button', {class: 'main', onclick: run(() => play({key: t.key}))}, 'reproduzir no Kodi'),
      t.state === 'pausado' || t.state === 'erro' ? el('button', {onclick: act('resume')}, 'retomar') : t.state !== 'concluído' && el('button', {onclick: act('pause')}, 'pausar'),
      el('button', {class: 'bad', onclick: () => removeMenu(t)}, 'remover')),
    t.probing && !t.tracks.some(x => x.lang) ? el('p', {class: 'dim'}, 'identificando o idioma do arquivo…') : null, missing(t),
    t.tracks.length ? [el('h3', {}, 'faixas no arquivo'), el('p', {}, 'áudio: ', tracks('audio'), el('br'), 'legendas embutidas: ', tracks('subtitle'))] : null,
    t.subs.length ? [el('h3', {}, 'legendas baixadas'), t.subs.map(s => el('p', {}, s.name))] : null,
    t.missing && el('p', {class: 'warn'}, '! Não achei o episódio neste pacote, e nada foi baixado. Marque abaixo o arquivo que você quer.'),
    el('h3', {}, 'arquivos'), !t.files.length && el('p', {class: 'dim'}, 'buscando metadados nos peers…'),
    t.files.map(f => el('div', {class: 'line'},
      !t.http && el('input', {type: 'checkbox', checked: f.wanted, 'aria-label': 'Baixar ' + f.path, onchange: e => act('files', {wanted: t.files.filter(x => x === f ? e.target.checked : x.wanted).map(x => x.index)})()}),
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

// ---------- teste das fontes ----------
async function testSources(q) {
  S.tests = {};
  const queue = [...S.cfg.testable];
  renderTests();
  await Promise.all([1, 2, 3, 4, 5].map(async () => {
    while (queue.length) {
      const {key} = queue.shift();
      S.tests[key] = await api('sources/test?' + new URLSearchParams({source: key, q})).catch(e => ({ok: false, error: e.message, ms: 0}));
      renderTests();
    }
  }));
}
function renderTests() {
  put('#tests', S.cfg.testable.map(({key, name}) => {
    const t = S.tests?.[key];
    if (!S.tests) return null;
    const cls = !t ? 'dim' : !t.ok ? 'bad' : t.count ? 'ok' : 'warn';
    return el('div', {class: 'line'}, el('div', {}, name, el('div', {class: cls}, !t ? 'testando…' : t.error || t.note)), t && el('span', {class: 'dim'}, `${(t.ms / 1000).toFixed(1).replace('.', ',')} s`));
  }));
}
const exportSources = run(async () => {
  const {text, skipped} = await api('sources/export');
  const url = URL.createObjectURL(new Blob([text], {type: 'application/json'}));
  el('a', {href: url, download: 'fontes.json'}).click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  toast(skipped.length ? `Ficaram de fora, por parecer ter credencial: ${skipped.join('; ')}` : 'fontes.json salvo, sem chaves.');
});
const importSources = run(async e => {
  const file = e.target.files[0];
  if (file) await save('sources/import', JSON.parse(await file.text()), 'Fontes somadas às atuais.');
});

function renderConfig() {
  const c = S.cfg;
  document.documentElement.dataset.theme = c.theme;
  $('meta[name=theme-color]').content = getComputedStyle(document.documentElement).getPropertyValue('--bg').trim();
  put('#addons', el('h3', {}, 'testar as fontes'),
    el('form', {class: 'form', onsubmit: run(async e => { e.preventDefault(); await testSources(e.target.q.value); })}, field('Palavra usada no teste', {name: 'q', value: 'brasil'}), el('button', {class: 'main'}, 'testar todas')),
    el('div', {id: 'tests'}),
    el('h3', {}, 'levar as fontes para outro lugar'), el('p', {class: 'dim'}, 'O arquivo fontes.json sai sem chaves de API. Na raiz do projeto, ele é carregado na primeira execução.'),
    el('div', {class: 'acts'}, el('button', {onclick: exportSources}, 'exportar'), el('label', {class: 'file'}, 'importar', el('input', {type: 'file', accept: '.json', onchange: importSources}))),
    el('h3', {}, 'addons'), el('p', {class: 'dim'}, 'Cole a URL do manifesto de qualquer addon do Stremio. Links stremio:// também servem.'),
    form('instalar addon', [field('URL do manifest.json', {name: 'url', required: true, placeholder: 'https://…/manifest.json'})], d => save('addons', d, 'Addon instalado.')),
    c.addons.map(a => removable(a.name, a.error ? `${a.host}: ${a.error}` : `${a.host}  fornece ${a.resources.join(', ')}`, 'addons', a.n, a.error ? 'bad' : 'dim')));
  put('#indexers', el('h3', {}, 'indexadores (torznab)'),
    el('p', {class: 'dim'}, 'O Jackett e o Prowlarr traduzem centenas de trackers, públicos e privados. No Jackett, um endereço só cobre todos os que você configurou:'),
    el('p', {}, el('code', {}, 'http://localhost:9117/api/v2.0/indexers/all/results/torznab/api')),
    form('testar e adicionar', [field('Nome', {name: 'name', placeholder: 'Jackett'}), field('Endereço torznab', {name: 'url', required: true}), field('Chave de API', {name: 'key', type: 'password', autocomplete: 'off'})], d => save('torznab', d, 'Indexador adicionado.')),
    c.torznab.map(t => removable(t.name, t.host + (t.keyless ? ': sem chave de API; remova e adicione de novo com a chave' : ''), 'torznab', t.n, t.keyless ? 'warn' : 'dim')),
    el('label', {class: 'line'}, el('input', {type: 'checkbox', checked: c.archive, onchange: run(e => save('settings', {archive: e.target.checked}))}), el('div', {}, 'Internet Archive', el('div', {class: 'dim'}, 'acervo livre e em domínio público, sem configuração'))),
    el('label', {class: 'line'}, el('input', {type: 'checkbox', checked: c.peertube, onchange: run(e => save('settings', {peertube: e.target.checked}))}), el('div', {}, 'PeerTube', el('div', {class: 'dim'}, 'vídeos independentes, com idioma e legendas informados pelo autor'))),
    el('label', {class: 'line'}, el('input', {type: 'checkbox', checked: c.eduplay, onchange: run(e => save('settings', {eduplay: e.target.checked}))}), el('div', {}, 'EduPlay', el('div', {class: 'dim'}, 'vídeos de universidades brasileiras que permitem download'))),
    el('h3', {}, 'identificar o idioma dos resultados'), el('p', {class: 'dim'}, 'Confere os 8 primeiros sem idioma a cada busca. Em torrents, conecta aos peers e baixa um trecho de cada um: seu IP fica visível para eles, mesmo que você não baixe o arquivo.'),
    el('div', {class: 'acts'}, [['all', 'tudo'], ['direct', 'só servidor direto'], ['off', 'desligado']].map(([k, v]) => el('button', {class: c.auto_check === k ? 'main' : '', onclick: run(() => save('settings', {auto_check: k}))}, v))),
    el('h3', {}, 'podcasts'), el('p', {class: 'dim'}, 'Já vêm Rádio Senado, Rádio USP e Podcast Unesp. Adicione o endereço RSS de qualquer podcast.'),
    form('salvar podcasts', [field('Um por linha', {name: 'podcasts', rows: 7, value: c.podcasts.join('\n')})], d => save('settings', {podcasts: d.podcasts.split('\n')})),
    el('h3', {}, 'trackers de anúncio'), el('p', {class: 'dim'}, 'Somados a links magnet para achar mais peers. Nunca são usados em arquivos .torrent.'),
    el('p', {}, 'Lista automática ', el('a', {href: 'https://github.com/ngosang/trackerslist', target: '_blank', rel: 'noreferrer'}, 'ngosang/trackerslist'), ', atualizada todo dia. ',
      el('span', {class: 'dim'}, c.listed.count ? `${c.listed.count} trackers, de ${new Date(c.listed.updated * 1000).toLocaleString('pt-BR')}.` : c.tracker_list === 'off' ? 'Desligada.' : 'Ainda não baixada' + (c.listed.error ? ` (${c.listed.error}).` : '.'))),
    el('div', {class: 'acts'}, [['best', 'os melhores'], ['all', 'todos'], ['off', 'desligada']].map(([k, v]) => el('button', {class: c.tracker_list === k ? 'main' : '', onclick: run(() => save('settings', {tracker_list: k}))}, v))),
    form('salvar trackers', [field('Seus trackers, um por linha', {name: 'trackers', rows: 7, value: c.trackers.join('\n')})], d => save('settings', {trackers: d.trackers.split('\n')})));
  renderTests();
  put('#kodi', el('div', {id: 'kodi-find'}, kodiFinder()), el('h3', {}, 'ver os arquivos no Kodi'), el('p', {}, 'Em Vídeos, Arquivos, Adicionar vídeos, digite este endereço:'), el('p', {}, el('code', {}, c.media_url)),
    el('p', {class: 'dim'}, c.protected ? `Usuário ${c.auth_user} e a senha definida em OMAT_PASSWORD.` : 'Sem senha: qualquer aparelho da rede acessa. Defina OMAT_PASSWORD para proteger.'),
    el('h3', {}, 'controlar o Kodi daqui'), el('p', {class: 'dim'}, 'No Kodi, ative Ajustes, Serviços, Controle, Permitir controle remoto via HTTP.'),
    form('salvar e testar', [field('Endereço do Kodi', {name: 'url', value: c.kodi.url, placeholder: '192.168.0.20:8080'}), field('Usuário', {name: 'user', value: c.kodi.user, placeholder: 'kodi', autocomplete: 'off'}), field('Senha', {name: 'password', type: 'password', autocomplete: 'new-password', placeholder: c.kodi.has_password ? 'salva; deixe vazio para manter' : ''})],
      async d => { await save('settings', {kodi: d}); if (d.url) await testKodi(); }),
    el('div', {class: 'acts'}, el('button', {onclick: run(async () => { await api('kodi/scan', {}); toast('O Kodi está atualizando a biblioteca.'); })}, 'atualizar biblioteca'),
      c.kodi.url && el('button', {onclick: run(async () => { const r = await api('kodi/shortcut', {}); toast(r.added ? 'Atalho criado nos Favoritos do Kodi.' : 'O atalho já estava nos Favoritos do Kodi.'); })}, 'criar atalho no Kodi')),
    el('h3', {}, 'endereço público'), form('salvar endereço', [field('Só se o Kodi não alcança o endereço acima (Docker, proxy, Tailscale)', {name: 'public_url', value: c.public_url, placeholder: 'http://192.168.0.10:8787'})], d => save('settings', d)));
  put('#settings', installPanel(), el('h3', {}, 'tema'), el('div', {class: 'acts'}, THEMES.map(t => el('button', {class: t === c.theme ? 'main' : '', onclick: run(() => save('settings', {theme: t}, t))}, t))),
    el('h3', {}, 'legendas automáticas'), el('p', {class: 'dim'}, 'Baixadas junto com filmes e séries escolhidos pela lista de títulos.'),
    el('div', {class: 'checks'}, Object.entries(c.languages).map(([k, v]) => el('label', {}, el('input', {type: 'checkbox', checked: c.sub_langs.includes(k), onchange: run(e => save('settings', {sub_langs: e.target.checked ? [...c.sub_langs, k] : c.sub_langs.filter(x => x !== k)}))}), v))),
    el('h3', {}, 'limites'), form('salvar limites', [field('Download em KB/s (0 = livre)', {name: 'down_kib', type: 'number', min: 0, value: c.down_kib}), field('Upload em KB/s (0 = livre)', {name: 'up_kib', type: 'number', min: 0, value: c.up_kib}), field('Parar de semear na proporção (0 = nunca)', {name: 'ratio', type: 'number', min: 0, step: 0.1, value: c.ratio})], d => save('settings', d)),
    el('h3', {}, 'pasta de downloads'), el('p', {}, el('code', {}, c.downloads)));
}

// ---------- menu, atalhos, navegação ----------
const HINTS = {1: '/ buscar · j k mover · h l janela · Enter baixar', 2: 'j k mover · p Kodi · espaço pausar · x remover', 3: '', 4: ''};
function go(n) {
  if (!(n >= 1 && n <= 4)) n = 1;
  S.space = n;
  document.querySelectorAll('.space').forEach((s, i) => s.classList.toggle('on', i + 1 === n));
  document.querySelectorAll('#spaces button').forEach((b, i) => { b.classList.toggle('on', i + 1 === n); b.ariaCurrent = i + 1 === n ? 'page' : null; });
  if (n === 4 && S.cfg && !S.cfg.kodi.url && !S.kodi) findKodi();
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
  ...(installEvent ? [['Instalar como aplicativo', install]] : []),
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
for (const id of ['#f-audio', '#f-subs', '#f-unknown', '#f-sort']) $(id).addEventListener('change', run(async () => {
  freeOrder(); renderResults(); renderDetail();
  if (id === '#f-audio' || id === '#f-subs') S.cfg = await api('settings', {audio: $('#f-audio').value, subs: $('#f-subs').value});
}));
// O idioma também entra na consulta às fontes, então refaz a busca.
for (const id of ['#f-type', '#f-audio']) $(id).addEventListener('change', () => { if (S.found && !S.found.collection) search(); });
document.querySelectorAll('#spaces button').forEach(b => b.addEventListener('click', () => go(+b.dataset.space)));
$('#menu-btn').addEventListener('click', mainMenu);
document.addEventListener('dragover', e => e.preventDefault());
async function addFiles(files) {
  for (const f of files) {
    const data = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result.split(',')[1]); r.onerror = () => no(new Error('não consegui ler o arquivo')); r.readAsDataURL(f); });
    await added((await api('torrents', {torrent: data})).key);
  }
}
document.addEventListener('drop', run(async e => { e.preventDefault(); await addFiles(e.dataTransfer.files); }));

// ---------- aplicativo ----------
let installEvent = null;
const standalone = () => matchMedia('(display-mode: standalone)').matches || navigator.standalone;
async function install() {
  const e = installEvent;
  installEvent = null;
  await e.prompt();
  renderConfig();
}
function installPanel() {
  if (standalone()) return null;
  const text = installEvent ? 'Abre em janela própria, com ícone no menu, e recebe links magnet e arquivos .torrent.'
    : /iPhone|iPad/.test(navigator.userAgent) ? 'No Safari, toque em Compartilhar e depois em Adicionar à Tela de Início.'
    : isSecureContext ? 'Use a opção de instalar no menu do navegador (Chrome, Chromium, Edge ou Brave).'
    : 'O navegador só instala aplicativos por HTTPS ou em localhost. Por este endereço ele ainda pode criar um atalho; para instalar no celular, veja "Aplicativo" no README.';
  return [el('h3', {}, 'aplicativo'), el('p', {class: 'dim'}, text), installEvent && el('div', {class: 'acts'}, el('button', {class: 'main', onclick: run(install)}, 'instalar'))].filter(Boolean);
}
addEventListener('beforeinstallprompt', e => { e.preventDefault(); installEvent = e; if (S.cfg) renderConfig(); });
addEventListener('appinstalled', () => { installEvent = null; if (S.cfg) renderConfig(); });
// Um link magnet só preenche o campo: qualquer site pode abrir este endereço, quem confirma é a pessoa.
function receive(url) {
  const magnet = new URL(url, location).searchParams.get('magnet') || '';
  if (!magnet.startsWith('magnet:')) return;
  history.replaceState(null, '', '/');
  go(1);
  $('#q').value = magnet;
  $('#q').focus();
  toast('Tecle Enter para baixar este link.');
}
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
const tick = () => $('#clock').textContent = new Date().toLocaleString('pt-BR', {weekday: 'long', hour: '2-digit', minute: '2-digit'});

run(async () => {
  tick(); setInterval(tick, 10000); go(+new URLSearchParams(location.search).get('area') || 1);
  while (!S.cfg) {
    try { S.cfg = await api('settings'); } catch {
      put('#results', el('p', {class: 'warn'}, 'O servidor omatorrent não está respondendo. Tentando de novo…'));
      await new Promise(ok => setTimeout(ok, 3000));
    }
  }
  for (const [id, k] of [['#f-audio', 'audio'], ['#f-subs', 'subs']]) {
    put(id, el('option', {value: ''}, 'qualquer'), Object.entries(S.cfg.languages).map(([v, n]) => el('option', {value: v}, n)));
    $(id).value = S.cfg[k];
  }
  renderConfig(); renderResults(); renderDetail();
  await refresh();
  setInterval(() => document.hidden || refresh(), 1500);
  if (innerWidth > 900) $('#q').focus();
  receive(location.href);
  window.launchQueue?.setConsumer(run(async p => {
    if (p.files?.length) await addFiles(await Promise.all(p.files.map(f => f.getFile())));
    else if (p.targetURL) receive(p.targetURL);
  }));
})();
