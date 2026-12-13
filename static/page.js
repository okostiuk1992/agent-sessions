const q=document.getElementById('q');
const proj=document.getElementById('proj');
// The project choice is kept in a cookie, so every tab and refresh uses it.
proj.addEventListener('change',()=>{
if(proj.value==='__more'){const m=proj.querySelector('[value=__more]');for(const [v,l] of JSON.parse(proj.dataset.more))proj.add(new Option(l,v),m);m.remove();
proj.value=document.cookie.match(/project=([^;]*)/)?decodeURIComponent(RegExp.$1):'';try{proj.showPicker();}catch(e){}return;}
document.cookie='project='+encodeURIComponent(proj.value)+';path=/;max-age=31536000;samesite=strict';location.reload();});
const byId = id => document.getElementById(id);
const theme = byId('theme');
theme.value = ['light','dark'].includes(document.documentElement.dataset.theme) ? document.documentElement.dataset.theme : 'system';
theme.onchange = () => {
  document.documentElement.dataset.theme = theme.value;
  localStorage.setItem('theme', JSON.stringify(theme.value));
};
const narrow = matchMedia('(max-width: 900px)');
function showMenu(expanded) {
  document.querySelector('.workspace').classList.toggle('compact', !expanded);
  byId('menu').setAttribute('aria-expanded', expanded);
  byId('menu').title = expanded ? 'Collapse navigation' : 'Expand navigation';
}
function resetMenu() { showMenu(!narrow.matches && !stored(localStorage, 'compact', false)); }
resetMenu();
narrow.addEventListener('change', resetMenu);
byId('menu').onclick = () => {
  const expand = byId('menu').getAttribute('aria-expanded') !== 'true';
  showMenu(expand);
  if (!narrow.matches) localStorage.setItem('compact', JSON.stringify(!expand));
};

const results = byId('results');
const group = byId('workspace').dataset.group;
const key = 'groups:' + group + ':' + proj.value;
const saved = stored(sessionStorage, key, {});
const groups = () => results.querySelectorAll('details[data-key]');
function restoreGroups() {
  for (const d of groups()) {
    if (typeof saved[d.dataset.key] === 'boolean') d.open = saved[d.dataset.key];
  }
}
restoreGroups();
results.addEventListener('toggle', e => {
  if (!e.target.matches('details[data-key]') || q.value) return;
  saved[e.target.dataset.key] = e.target.open;
  sessionStorage.setItem(key, JSON.stringify(saved));
}, true);
function filter() {
  const term = q.value.trim().toLowerCase();
  const rows = [...results.querySelectorAll('[data-search]')];
  for (const row of rows) row.hidden = !row.dataset.search.includes(term);
  for (const d of groups()) {
    d.hidden = !!term && !d.querySelector('[data-search]:not([hidden])');
    if (term && !d.hidden) d.open = true;
  }
  byId('no-results').hidden = !term || rows.some(row => !row.hidden);
}
q.oninput = filter;
byId('clear').onclick = () => { q.value = ''; filter(); q.focus(); };
document.addEventListener('click', event => {
  for (const menu of document.querySelectorAll('.more[open]')) {
    if (!menu.contains(event.target)) menu.open = false;
  }
  if (event.target.closest('[data-reset]')) {
    event.preventDefault();
    document.cookie = 'project=;path=/;max-age=0;samesite=strict';
    location.reload();
  }
});
document.addEventListener('keydown', event => {
  if (event.key !== 'Escape') return;
  const menu = document.querySelector('.more[open]');
  if (menu) { menu.open = false; menu.querySelector('summary').focus(); }
});

function tick() {
  for (const el of results.querySelectorAll('.since,[data-time]')) {
    const mins = Math.floor((Date.now()/1000 - Number(el.dataset.t || el.dataset.time))/60);
    const age = mins < 1 ? 'Just now' : mins < 60 ? mins+' min' : Math.floor(mins/60)+' h '+(mins%60)+' min';
    el.textContent = el.classList.contains('since') ? ' · '+age : age;
  }
}
tick();
setInterval(tick, 30000);

async function readPage(url) {
  const response = await fetch(url, {cache:'no-store'});
  if (!response.ok) throw Error('HTTP '+response.status);
  return response.text();
}
const parsePage = text => new DOMParser().parseFromString(text, 'text/html');
const tabs = document.querySelector('nav.tabs');
const paused = () => document.hidden || getSelection().toString() || document.querySelector('.more[open],dialog[open]');
function updateList(page) {
  const focused = document.activeElement;
  const session = focused.closest('[data-session]')?.dataset.session;
  const rows = [...results.querySelectorAll('[data-session]')];
  const anchor = rows.find(row => row.getBoundingClientRect().bottom > 0);
  const top = anchor?.getBoundingClientRect().top;
  for (const id of ['links','health','usage','results']) {
    const target = byId(id), incoming = page.getElementById(id);
    if (!target.isEqualNode(incoming)) target.replaceChildren(...incoming.childNodes);
  }
  const picker = page.getElementById('proj');
  if (picker.value !== proj.value) { location.reload(); return; }
  if (focused !== proj && !proj.isEqualNode(picker)) {
    proj.dataset.more = picker.dataset.more;
    proj.replaceChildren(...picker.childNodes);
  }
  restoreGroups();
  filter();
  tick();
  document.dispatchEvent(new Event('groupschanged'));
  for (const row of results.querySelectorAll('[data-session]')) {
    if (row.dataset.session === anchor?.dataset.session && top < 0 && row.offsetHeight) {
      window.scrollBy(0, row.getBoundingClientRect().top-top);
    }
    if (row.dataset.session === session && !focused.isConnected) {
      row.querySelector(focused.matches('button') ? 'button' : '.latest')?.focus({preventScroll:true});
    }
  }
  markPreview();
  if (!preview.hidden) loadPreview(full.href, true);
  tabs.dataset.version = page.querySelector('nav.tabs').dataset.version;
}
let updating = false;
async function refresh() {
  if (updating || paused()) return;
  updating = true;
  try {
    const version = await readPage('/version');
    if (version !== tabs.dataset.version) {
      const page = parsePage(await readPage(location.pathname+location.search));
      if (!paused()) updateList(page);
    }
    byId('live').textContent = 'Live';
    byId('live').classList.remove('off');
  } catch (error) {
    byId('live').textContent = 'Retrying';
    byId('live').classList.add('off');
    byId('live').title = error.message;
  } finally { updating = false; }
}
setInterval(refresh, 2000);

const preview = byId('preview'), full = byId('full'), conversation = byId('conversation');
let requestId = 0;
function markPreview() {
  for (const link of results.querySelectorAll('.latest')) {
    const current = !preview.hidden && link.href === full.href;
    const row = link.closest('tr');
    row.classList.toggle('selected', current);
    const button = row.querySelector('.inspect');
    button.setAttribute('aria-expanded', current);
    button.setAttribute('aria-label', (current ? 'Close details for ' : 'Show details for ') + link.textContent);
  }
}
function closePreview() {
  const focus = results.querySelector('.selected .latest');
  requestId++;
  preview.hidden = true;
  conversation.replaceChildren();
  markPreview();
  focus?.focus({preventScroll:true});
}
async function loadPreview(url, live = false) {
  const request = ++requestId;
  if (!live) {
    preview.hidden = false;
    full.href = url;
    markPreview();
    conversation.textContent = 'Loading conversation…';
    preview.scrollTop = 0;
    byId('close-preview').focus({preventScroll:true});
  }
  try {
    const article = parsePage(await readPage(url)).getElementById('transcript');
    if (request !== requestId) return;
    if (!article) throw Error('Transcript unavailable');
    article.querySelector('#collapse').remove();
    article.removeAttribute('id');
    if (live) {
      if (conversation.contains(document.activeElement)) return;
      const previous = new Map([...conversation.querySelectorAll('.turn')].map(d => [d.dataset.key,d.open]));
      for (const d of article.querySelectorAll('.turn')) {
        if (previous.has(d.dataset.key)) d.open = previous.get(d.dataset.key);
      }
    }
    const position = preview.scrollTop;
    conversation.replaceChildren(article);
    preview.scrollTop = position;
  } catch (error) {
    if (request === requestId) conversation.textContent = 'Could not load this session. '+error.message;
  }
}
results.addEventListener('click', event => {
  const target = event.target.closest('.latest,.inspect');
  if (!target || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  const link = target.closest('tr').querySelector('.latest');
  if (!preview.hidden && link.href === full.href) closePreview();
  else loadPreview(link.href);
});
byId('close-preview').onclick = closePreview;
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !preview.hidden && !document.querySelector('dialog[open]')) closePreview();
});
markPreview();
