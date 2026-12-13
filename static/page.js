const q=document.getElementById('q');
const proj=document.getElementById('proj');
// The project choice is kept in a cookie, so every tab and refresh uses it.
proj.addEventListener('change',()=>{
if(proj.value==='__more'){const m=proj.querySelector('[value=__more]');for(const [v,l] of JSON.parse(proj.dataset.more))proj.add(new Option(l,v),m);m.remove();
proj.value=document.cookie.match(/project=([^;]*)/)?decodeURIComponent(RegExp.$1):'';try{proj.showPicker();}catch(e){}return;}
document.cookie='project='+encodeURIComponent(proj.value)+';path=/;max-age=31536000;samesite=strict';location.reload();});
const byId = id => document.getElementById(id);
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
  if (!e.target.matches('details[data-key]') || activeFilters()) return;
  saved[e.target.dataset.key] = e.target.open;
  sessionStorage.setItem(key, JSON.stringify(saved));
}, true);
const fields = [q, ...document.querySelectorAll('#filters select,#overlap,#git-filter')];
const activeFilters = () => fields.some(f => f.type === 'checkbox' ? f.checked : f.value);
function options(id, values, names = {}) {
  const select = byId(id), current = select.value;
  const items = new Set(values);
  if (current) items.add(current);
  select.length = 1;
  for (const item of [...items].sort()) select.add(new Option(Object.hasOwn(names,item) ? names[item] : item,item));
  select.value = current;
}
function updateFilters() {
  if (!byId('filters')) return;
  const rows = [...results.querySelectorAll('[data-session]')];
  options('agent',rows.map(r => r.dataset.agent),{claude:'Claude Code',codex:'Codex',agy:'Antigravity'});
  options('model',rows.flatMap(r => JSON.parse(r.dataset.models)));
  options('status',rows.map(r => r.dataset.state),{review:'Ready for review',idle:'Idle',active:'Working',stalled:'Stalled',waiting:'Waiting'});
}
function filter() {
  const term = q.value.trim().toLowerCase();
  const rows = [...results.querySelectorAll('[data-search]')];
  const active = activeFilters();
  if (byId('reset-filters')) {
    byId('reset-filters').hidden = !active;
    byId('clear').hidden = true;
  }
  for (const row of rows) {
    const data = row.dataset;
    row.hidden = !data.search.includes(term);
    const extra = row.querySelector('.extra-files');
    if (extra && term && [...extra.querySelectorAll('code')].some(path=>path.textContent.toLowerCase().includes(term))) {
      extra.dataset.before ??= String(extra.open);
      extra.open = true;
    } else if (extra?.hasAttribute('data-before')) {
      extra.open = extra.dataset.before === 'true';
      delete extra.dataset.before;
    }
    const facet = byId('git-filter')?.value;
    if (facet && !data.facets.split(' ').includes(facet)) row.hidden = true;
    if (!data.session || !byId('filters')) continue;
    row.hidden ||= !!((byId('agent').value && data.agent !== byId('agent').value) ||
      (byId('model').value && !JSON.parse(data.models).includes(byId('model').value)) ||
      (byId('status').value && data.state !== byId('status').value) ||
      (byId('hours').value && Date.now()/1000-data.ts > Number(byId('hours').value)*3600) ||
      (byId('overlap').checked && data.overlap !== '1'));
  }
  for (const d of groups()) {
    d.hidden = !!active && !d.querySelector('[data-search]:not([hidden])');
    if (active && !d.hidden) d.open = true;
    if (d.matches('.file-group')) updateComparison(d);
  }
  if (!preview.hidden && ![...results.querySelectorAll('tr:not([hidden]) .latest')].some(a => a.href === full.href)) {
    closePreview();
  }
  if (byId('sort-order')) organizeRows();
  byId('no-results').hidden = !active || rows.some(row => !row.hidden);
  document.dispatchEvent(new Event('groupschanged'));
}
function applyFields(values) {
  for (const f of fields) {
    const value = f.closest('[hidden]') ? '' : values[f.id] || '';
    if (f.type === 'checkbox') f.checked = value === '1';
    else {
      if (f.matches('select') && ![...f.options].some(o => o.value === value)) f.add(new Option(value,value));
      f.value = value;
    }
  }
  restoreGroups();
  filter();
}
updateFilters();
for (const field of fields) field.addEventListener(field === q ? 'input' : 'change', () => {
  if (!activeFilters()) restoreGroups();
  filter();
});
byId('clear').onclick = () => { applyFields({}); q.focus(); };
if (byId('filters')) {
  const toggles = [byId('presets'), byId('explain')];
  function disclose(button, open) {
    button.setAttribute('aria-expanded', open);
    const panel = byId(button.getAttribute('aria-controls'));
    panel.hidden = !open;
    if (panel.matches('details')) panel.open = open;
  }
  for (const button of toggles) {
    button.onclick = () => {
      const open = button.getAttribute('aria-expanded') !== 'true';
      for (const other of toggles) {
        if (other !== button && !other.closest('[hidden]')) disclose(other, false);
      }
      disclose(button, open);
    };
  }
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || document.querySelector('dialog[open],.more[open]')) return;
    const button = toggles.find(b => b.getAttribute('aria-expanded') === 'true');
    if (!button) return;
    event.stopImmediatePropagation();
    disclose(button, false);
    button.focus();
  });
  byId('reset-filters').onclick = byId('clear').onclick;
  const storageKey = 'filters:'+proj.value;
  const entries = stored(localStorage,storageKey,[]);
  const presets = Array.isArray(entries) ? entries.filter(e => typeof e?.label === 'string' &&
    fields.every(f => typeof e[f.id] === 'string')) : [];
  function showPresets() {
    byId('preset-count').textContent = presets.length || '';
    byId('saved').replaceChildren();
    for (const entry of presets) {
      const row = document.createElement('div'), apply = document.createElement('button'), remove = document.createElement('button');
      apply.textContent = entry.label;
      apply.onclick = () => { applyFields(entry); disclose(byId('presets'),false); byId('presets').focus(); };
      remove.className = 'alt';
      remove.textContent = 'Remove';
      remove.setAttribute('aria-label', 'Remove '+entry.label);
      remove.onclick = () => { presets.splice(presets.indexOf(entry),1); savePresets(); byId('save-info').textContent = 'Filter removed.'; };
      row.append(apply,remove);
      byId('saved').append(row);
    }
  }
  function savePresets() {
    localStorage.setItem(storageKey,JSON.stringify(presets));
    showPresets();
  }
  byId('name').oninput = () => { byId('save-info').textContent = ''; };
  byId('save-form').onsubmit = event => {
    event.preventDefault();
    const label = byId('name').value.trim();
    if (!label || presets.some(entry => entry.label === label)) {
      byId('save-info').textContent = 'Enter a unique name.';
      return;
    }
    const entry = {label};
    for (const f of fields) entry[f.id] = f.type === 'checkbox' ? String(Number(f.checked)) : f.value;
    presets.push(entry);
    savePresets();
    byId('name').value = '';
    byId('save-info').textContent = 'Filter saved.';
  };
  showPresets();
}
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
  if (menu) { event.stopImmediatePropagation(); menu.open = false; menu.querySelector('summary').focus(); }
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
  const oldGroups = new Map([...groups()].map(d => [d.dataset.key,d.open]));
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
  updateFilters();
  restoreGroups();
  filter();
  for (const d of groups()) {
    if (oldGroups.has(d.dataset.key)) d.open = oldGroups.get(d.dataset.key);
  }
  tick();
  document.dispatchEvent(new Event('groupschanged'));
  for (const row of results.querySelectorAll('[data-session]')) {
    if (row.dataset.session === anchor?.dataset.session && window.scrollY > 0 && row.offsetHeight) {
      window.scrollBy(0, row.getBoundingClientRect().top-top);
    }
    if (row.dataset.session === session && !focused.isConnected) {
      row.querySelector(focused.matches('.favorite') ? '.favorite' : focused.matches('button') ? '.inspect' : '.latest')?.focus({preventScroll:true});
    }
  }
  markPreview();
  if (!preview.hidden && !paused()) loadPreview(full.href, true);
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
    } else if (!preview.hidden && !paused()) {
      const shown = conversation.querySelector('[data-version]');
      const url = new URL(full.href);
      if (shown && await readPage('/version'+url.search) !== shown.dataset.version &&
          !preview.hidden && full.href === url.href && !paused()) await loadPreview(url.href, true);
    }
    byId('live').title = '';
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
const mobilePreview = matchMedia('(max-width:800px)');
function lockBackground() {
  const locked = !preview.hidden && mobilePreview.matches;
  for (const element of document.querySelectorAll('.top,.tabs,#workspace> :not(.split),.list')) element.inert = locked;
}
mobilePreview.addEventListener('change', lockBackground);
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
  const focus = results.querySelector('.selected:not([hidden]) .latest');
  requestId++;
  preview.hidden = true;
  lockBackground();
  conversation.original = null;
  conversation.replaceChildren();
  markPreview();
  focus?.focus({preventScroll:true});
}
async function loadPreview(url, live = false) {
  const request = ++requestId;
  if (!live) {
    preview.hidden = false;
    lockBackground();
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
    const original = article.cloneNode(true);
    if (live) {
      if (conversation.contains(document.activeElement) && document.activeElement.matches('input,textarea,[contenteditable],:focus-visible') || paused()) return;
      if (conversation.original?.isEqualNode(article)) return;
      const previous = new Map([...conversation.querySelectorAll('.turn')].map(d => [d.dataset.key,d.hasAttribute('data-before') ? d.dataset.before === 'true' : d.open]));
      for (const d of article.querySelectorAll('.turn')) {
        if (previous.has(d.dataset.key)) d.open = previous.get(d.dataset.key);
      }
    }
    preview.style.setProperty('--preview-offset',preview.querySelector('.preview-head').offsetHeight+'px');
    const active = live && conversation.querySelector('.pane-nav [aria-pressed=true]')?.textContent;
    conversation.original = original;
    const search = article.querySelector('.turn-search');
    if (live && search) {
      search.value = conversation.querySelector('.turn-search')?.value || '';
    }
    setupPanels(article, active);
    const position = preview.scrollTop;
    conversation.replaceChildren(article);
    preview.scrollTop = position;
  } catch (error) {
    if (request === requestId) conversation.original = null;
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

const dialog = byId('search-dialog'), quick = byId('quick'), matches = byId('matches');
async function quickSearch() {
  if (dialog.open) return;
  dialog.showModal();
  quick.value = '';
  quick.focus();
  const entries = [...byId('links').querySelectorAll('a')].map(a => ['Page',a.title,a.href]);
  const projects = allProjectOptions();
  for (const [path,name] of projects) entries.push(['Project',name,'/',path]);
  let note = 'Loading sessions…';
  function paint() {
    const term = quick.value.toLowerCase().trim();
    const found = entries.filter(([kind,title,,tags]) => [kind,title,tags].some(t => t?.toLowerCase().includes(term)));
    byId('quick-info').textContent = note+' · '+found.length+' matches'+(found.length > 50 ? ' · Showing 50' : '');
    matches.replaceChildren();
    for (const [kind,title,url,tags] of found.slice(0,50)) {
      const a = document.createElement('a'), label = document.createElement('small');
      a.href = url;
      label.textContent = kind;
      a.append(label,title);
      a.onclick = () => {
        if (kind === 'Project') document.cookie = 'project='+encodeURIComponent(tags)+';path=/;max-age=31536000;samesite=strict';
        dialog.close();
      };
      matches.append(a);
    }
  }
  quick.oninput = paint;
  paint();
  try {
    const page = parsePage(await readPage('/?g=all'));
    for (const row of page.querySelectorAll('[data-session]')) {
      const link = row.querySelector('.latest');
      entries.push([row.dataset.agent,link.textContent,link.href,row.dataset.search]);
    }
    note = 'Sessions in '+proj.selectedOptions[0].text;
  } catch { note = 'Could not load sessions'; }
  if (quick.oninput === paint) paint();
}
byId('search-button').onclick = quickSearch;
byId('cancel-search').onclick = () => dialog.close();
document.addEventListener('keydown', e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault();
    quickSearch();
    return;
  }
  if (dialog.open && e.key === 'Enter' && e.target === quick) matches.firstChild?.click();
  if (!['ArrowDown','ArrowUp'].includes(e.key)) return;
  if (!dialog.open && e.target === byId('close-preview') && !mobilePreview.matches) {
    const links = [...results.querySelectorAll('.latest')].filter(a => a.offsetHeight);
    const index = links.findIndex(a => a.href === full.href);
    if (index >= 0) {
      e.preventDefault();
      const next = links[(index+links.length+(e.key === 'ArrowDown' ? 1 : -1))%links.length];
      loadPreview(next.href);
      next.scrollIntoView({block:'nearest'});
    }
    return;
  }
  if (!dialog.open && !e.target.matches('body,.latest,#q')) return;
  const links = [...document.querySelectorAll(dialog.open ? '#matches a' : '#results .latest')].filter(a => a.offsetHeight);
  if (!links.length) return;
  e.preventDefault();
  const i = links.indexOf(e.target);
  links[i < 0 ? 0 : (i+links.length+(e.key === 'ArrowDown' ? 1 : -1))%links.length].focus();
});

results.addEventListener('click', async event => {
  const button = event.target.closest('.command button');
  if (!button) return;
  const code = button.previousElementSibling;
  const original = button.closest('.file-group') ? 'Copy path' : 'Copy command';
  try {
    await navigator.clipboard.writeText(code.textContent);
    button.textContent = 'Copied';
  } catch {
    getSelection().selectAllChildren(code);
    button.textContent = 'Copy manually';
  }
  setTimeout(() => { button.textContent = original; }, 2500);
});

for (const [id, unit] of [['nav-width','px'], ['pane-width','%']]) {
  const slider = byId(id);
  slider.value = stored(localStorage, id, Number(slider.value));
  const applyWidth = () => document.documentElement.style.setProperty('--'+id, slider.value + unit);
  applyWidth();
  slider.oninput = applyWidth;
  slider.onchange = () => localStorage.setItem(id, slider.value);
  slider.title = slider.getAttribute('aria-label');
}

const density = byId('density');
if (density) {
  function setDensity(compact) {
    results.classList.toggle('dense', compact);
    density.setAttribute('aria-pressed', compact);
  }
  setDensity(stored(localStorage, 'dense', false));
  density.onclick = () => {
    setDensity(!results.classList.contains('dense'));
    localStorage.setItem('dense', results.classList.contains('dense'));
  };
}

function updateComparison(group) {
  const panel = group.querySelector('.comparison');
  const button = group.querySelector('.compare');
  const rows = [...group.querySelectorAll('tr[data-session]:not([hidden])')];
  button.hidden = rows.length < 2;
  if (button.hidden) panel.hidden = true;
  button.textContent = panel.hidden ? 'Compare sessions' : 'Close comparison';
  button.setAttribute('aria-expanded', !panel.hidden);
  panel.replaceChildren();
  if (panel.hidden) return;
  for (const row of rows) {
    const card = document.createElement('section');
    const link = row.querySelector('.latest').cloneNode(true);
    link.className = 'transcript-link';
    const meta = document.createElement('p');
    const status = [...byId('status').options].find(o=>o.value===row.dataset.state)?.textContent || row.dataset.state;
    meta.textContent = [row.querySelector('.tag').textContent, status, ...[...row.querySelectorAll('.work')].map(w=>w.textContent)].join(' · ');
    card.append(link,meta);
    const question = row.querySelector('.question,.first');
    if (question) card.append(question.cloneNode(true));
    panel.append(card);
  }
}
results.addEventListener('click', event => {
  const button = event.target.closest('.compare');
  if (!button) return;
  const panel = button.nextElementSibling;
  panel.hidden = !panel.hidden;
  updateComparison(button.closest('.file-group'));
});
document.querySelectorAll('.file-group').forEach(updateComparison);

function setupPanels(article, active) {
  const nav = document.createElement('div');
  nav.className = 'pane-nav';
  const panes = new Map([
    ['Conversation', '.turn,.bar,.turn-search,.hits'],
    ['Changes', 'details:not(.turn,.subagents,.more)'],
    ['Subagents', '.subagents'],
    ['Memory', '.memory-slot']
  ]);
  const children = [...article.children];
  const choose = name => {
    article.dataset.pane = name;
    for (const button of nav.children) button.setAttribute('aria-pressed', button.textContent === name);
    for (const [title,selector] of panes) {
      if (title === 'Memory') continue;
      for (const child of children.filter(c=>c.matches(selector))) child.hidden = title !== name;
    }
    if (name === 'Conversation') searchTurns(article.querySelector('.turn-search'));
  };
  for (const [name,selector] of panes) {
    if (!children.some(c=>c.matches(selector))) continue;
    const button = document.createElement('button');
    button.className = 'alt';
    button.textContent = name;
    button.onclick = () => choose(name);
    nav.append(button);
  }
  const actions = article.querySelector('.actions');
  if (actions) actions.after(nav);
  else article.querySelector('.turn-search').before(nav);
  const unavailable = document.createElement('p');
  unavailable.className = 'unlinked muted';
  unavailable.textContent = 'No linked MemConstruct data. Check the connection on Overview.';
  article.append(unavailable);
  choose([...nav.children].some(b=>b.textContent===active)?active:'Conversation');
}
function movePreview(step) {
  const urls = [...new Set([...results.querySelectorAll('tr:not([hidden]) .latest')].map(a=>a.href))];
  const index = urls.indexOf(full.href);
  if (index < 0) return;
  loadPreview(urls[(index+step+urls.length)%urls.length]);
}
byId('previous').onclick=()=>movePreview(-1);
byId('next').onclick=()=>movePreview(1);

const savedSet = key => new Set([].concat(stored(localStorage,key,null)||[]).filter(v=>typeof v==='string'));
const favorites=savedSet('favorites'), pins=savedSet('pinned-projects');
function flip(set, key, value) {
  if (set.has(value)) set.delete(value); else set.add(value);
  try { localStorage.setItem(key,JSON.stringify([...set])); } catch {}
  organizeRows();
}
function shortcut(container, text, click) {
  const button=document.createElement('button');
  button.className='alt';
  button.textContent=text;
  button.onclick=click;
  container.append(button);
}
function organizeRows() {
  const rows=[...results.querySelectorAll('tr[data-session]')];
  const count=list=>new Set(list.map(r=>r.dataset.session)).size;
  byId('matches-count').textContent=count(rows.filter(r=>!r.hidden))+' of '+count(rows)+' sessions';
  const chips=byId('chips');
  chips.replaceChildren();
  for(const field of fields) {
    if(field.type==='checkbox'?!field.checked:!field.value) continue;
    const label=field===q?q.value:field.selectedOptions?.[0]?.text||'File overlaps';
    shortcut(chips,label+' ×',()=>{
      if(field.type==='checkbox')field.checked=false;
      else field.value='';
      field.dispatchEvent(new Event(field===q?'input':'change'));
      field.focus();
    });
  }
  const shortcuts=byId('pins');
  shortcuts.replaceChildren();
  if(proj.value)shortcut(shortcuts,pins.has(proj.value)?'Unpin project':'Pin project',()=>{flip(pins,'pinned-projects',proj.value);byId('pins').firstChild.focus();});
  for(const [path,name] of allProjectOptions()) {
    if(path!==proj.value&&pins.has(path))shortcut(shortcuts,name,()=>{
      if(![...proj.options].some(o=>o.value===path))proj.add(new Option(name,path));
      proj.value=path;
      proj.dispatchEvent(new Event('change'));
    });
  }
  const mode=byId('sort-order').value;
  const rank=d=>({
    active:Number(d.state!=='active'),wait:d.state==='waiting'?Number(d.ts):Infinity,
    tokens:-Number(d.tokens),favorite:Number(!favorites.has(d.session)),default:0
  })[mode];
  rows.forEach((row,index)=>{
    row.dataset.initial??=index;
    const button=row.querySelector('.favorite');
    const on=favorites.has(row.dataset.session);
    button.setAttribute('aria-label','Favorite session · '+row.querySelector('.latest').textContent);
    button.textContent=on?'★':'☆';
    button.setAttribute('aria-pressed',String(on));
    button.onclick=()=>{flip(favorites,'favorites',row.dataset.session);button.focus();};
  });
  for(const body of new Set(rows.map(r=>r.parentElement))) {
    const ordered=[...body.rows].sort((a,b)=>rank(a.dataset)-rank(b.dataset)||a.dataset.initial-b.dataset.initial);
    ordered.forEach((row,i)=>{if(body.rows[i]!==row)body.insertBefore(row,body.rows[i]);});
  }
}
if(byId('sort-order')) {
  byId('sort-order').onchange=organizeRows;
  organizeRows();
  document.addEventListener('keydown',event=>{
    if(dialog.open||event.ctrlKey||event.metaKey||event.altKey||!['j','k'].includes(event.key)||
       event.target.closest('input,textarea,select,[contenteditable],dialog'))return;
    const step=event.key==='j'?1:-1;
    if(!preview.hidden)return movePreview(step);
    const links=[...results.querySelectorAll('.latest')].filter(a=>a.offsetHeight);
    const current=links.indexOf(document.activeElement.closest('tr')?.querySelector('.latest'));
    links[current<0?0:(current+step+links.length)%links.length]?.focus();
  });
}

function allProjectOptions() {
  const projects = [...proj.options].filter(o => o.value !== '__more').map(o => [o.value,o.text]);
  if (proj.querySelector('[value=__more]')) projects.push(...JSON.parse(proj.dataset.more));
  return projects;
}
