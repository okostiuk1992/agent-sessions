const q=document.getElementById('q');
const proj=document.getElementById('proj');
// The project choice is kept in a cookie, so every tab and refresh uses it.
function chooseProject(path) {
  document.cookie='project='+encodeURIComponent(path)+';path=/;max-age=31536000;samesite=strict';
  location.reload();
}
const projectList = document.getElementById('proj-list'), projectSearch = document.getElementById('proj-search');
const projectLinks = document.getElementById('proj-links'), projectName = document.getElementById('proj-name');
function allProjectOptions() {
  return [['','All projects'], ...JSON.parse(projectList.dataset.projects)];
}
// The rows are built when the list opens and when the search changes, so a refresh
// never moves them while the user picks a project.
function paintProjectRows() {
  const query = projectSearch.value.trim().toLowerCase();
  const shown = allProjectOptions().filter(([path,name]) => query ? (name+' '+path).toLowerCase().includes(query) && path : true);
  projectLinks.replaceChildren(...shown.map(([path,name,ts]) => {
    const row = document.createElement('button'), title = document.createElement('span');
    row.type = 'button';
    row.className = 'project-row';
    row.value = path;
    if (path === proj.value) row.setAttribute('aria-current','true');
    title.textContent = name;
    row.append(title);
    if (path) {
      const detail = document.createElement('small'), mins = minutesSince(ts);
      detail.textContent = path+' · '+(mins < 1 ? 'just now' : ageText(mins)+' ago');
      row.append(detail);
    }
    return row;
  }));
  if (!shown.length) {
    const none = document.createElement('p');
    none.className = 'muted';
    none.textContent = 'No project matches.';
    projectLinks.append(none);
  }
}
projectList.addEventListener('toggle', event => {
  if (event.newState !== 'open') return;
  projectSearch.value = '';
  paintProjectRows();
  // On a touch screen, the focus would raise the keyboard over the list.
  if (matchMedia('(pointer: fine)').matches) projectSearch.focus();
});
projectSearch.addEventListener('input', paintProjectRows);
projectLinks.addEventListener('click', event => {
  const row = event.target.closest('button');
  if (row) chooseProject(row.value);
});
// Enter in the search opens the first match. The arrow keys move between the rows.
projectList.addEventListener('keydown', event => {
  const rows = [...projectLinks.querySelectorAll('button')];
  if (event.key === 'Enter' && event.target === projectSearch && projectSearch.value.trim()) rows[0]?.click();
  if (!['ArrowDown','ArrowUp'].includes(event.key)) return;
  event.preventDefault();
  const next = rows.indexOf(document.activeElement) + (event.key === 'ArrowDown' ? 1 : -1);
  (next < 0 ? projectSearch : rows[Math.min(next, rows.length-1)] || projectSearch).focus();
});
const byId = id => document.getElementById(id);
const narrow = matchMedia('(max-width: 900px)');
function showMenu(expanded) {
  document.querySelector('.workspace').classList.toggle('compact', !expanded);
  byId('menu').setAttribute('aria-expanded', expanded);
  byId('menu').title = expanded ? 'Collapse navigation' : 'Expand navigation';
  byId('menu').setAttribute('aria-label',byId('menu').title);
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
const savedSet = key => new Set([].concat(stored(localStorage,key,null)||[]).filter(v=>typeof v==='string'));
let favorites = savedSet('favorites');
function eligible(row) {
  return group !== 'favorites' || favorites.has(row.dataset.session);
}
const fields = [q, ...document.querySelectorAll('#filters select,#overlap,#git-filter')];
const unavailable = f => f.hidden || Boolean(f.closest('.overlap-filter[hidden]'));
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
  const rows = [...results.querySelectorAll('[data-session]')].filter(eligible);
  options('agent',rows.map(r => r.dataset.agent),{claude:'Claude Code',codex:'Codex',agy:'Antigravity'});
  options('model',rows.flatMap(r => JSON.parse(r.dataset.models)));
  options('status',rows.map(r => r.dataset.state),{review:'Ready for review',idle:'Idle',active:'Working',stalled:'Stalled',waiting:'Waiting'});
}
function filter() {
  const term = q.value.trim().toLowerCase();
  const rows = [...results.querySelectorAll('[data-search]')];
  const active = activeFilters();
  if (byId('reset-filters')) {
    byId('clear').hidden = true;
  }
  for (const row of rows) {
    const data = row.dataset;
    row.hidden = !eligible(row) || !data.search.includes(term);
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
  if (!preview.hidden && ![...results.querySelectorAll('[data-session]:not([hidden]) .latest')].some(a => a.href === full.href)) {
    closePreview();
  }
  organizeRows();
  byId('no-results').hidden = !active || !rows.some(eligible) || rows.some(row => !row.hidden);
  document.dispatchEvent(new Event('groupschanged'));
}
function applyFields(values) {
  for (const f of fields) {
    const value = unavailable(f) ? '' : values[f.id] || '';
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
function setupViews() {
  const toggles = [byId('presets'), byId('more-filters'), byId('explain')];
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
        if (other !== button && other.getAttribute('aria-expanded') === 'true') disclose(other, false);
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
    (button.id==='explain' ? byId('more-filters') : button).focus();
  }, true);
  const trigger = byId('presets'), panel = byId('preset-panel');
  const storageKey = 'filters:'+proj.value, lastKey = 'last-view:'+proj.value;
  const sort = byId('sort-order'), modal = byId('view-dialog'), name = byId('name');
  const info = byId('save-info'), undo = byId('undo-view'), error = byId('view-error');
  const scope = projectName.textContent;
  byId('view-scope').textContent = scope+' · This browser';
  byId('view-location').textContent = 'Available in '+scope+' on this browser.';
  let entries = stored(localStorage,storageKey,[]);
  let views = (Array.isArray(entries) ? entries : []).filter(v => typeof v?.label === 'string' &&
    fields.every(f => typeof v[f.id] === 'string')).map(v=>({
      ...v, sort:[...sort.options].some(o=>o.value===v.sort) ? v.sort : 'default'
    }));
  let selected = stored(localStorage,lastKey,'');
  const close = () => disclose(trigger,false);
  function message(text, reverse) {
    info.textContent = text;
    undo.hidden = !reverse;
    undo.onclick = reverse || null;
  }
  function persist(next, label) {
    try {
      const latest = JSON.parse(localStorage.getItem(storageKey) || '[]');
      if (JSON.stringify(latest)!==JSON.stringify(entries)) {
        const warning = 'Saved views changed in another tab. Reload this page before saving.';
        if (modal.open) error.textContent = warning;
        else message(warning);
        return false;
      }
      localStorage.setItem(storageKey,JSON.stringify(next));
      entries = next;
    } catch {
      const problem = 'This browser could not save the change.';
      if (modal.open) error.textContent = problem;
      else message(problem);
      return false;
    }
    views = next;
    remember(label);
    return true;
  }
  function remember(label) {
    selected = label;
    try { localStorage.setItem(lastKey,JSON.stringify(label)); } catch {}
    showViews();
  }
  function settings() {
    const data = {sort:sort.value};
    for (const f of fields) data[f.id] = f.type==='checkbox' ? String(Number(f.checked)) : f.value;
    return data;
  }
  function describe(data) {
    const labels = [];
    for (const f of fields) {
      const value = data[f.id];
      if (f.type==='checkbox') { if (value==='1') labels.push('File overlaps'); }
      else if (f===q && value) labels.push('Search “'+value+'”');
      else if (value) labels.push([...f.options].find(o=>o.value===value)?.text || value);
    }
    labels.push([...sort.options].find(o=>o.value===data.sort).text);
    return labels;
  }
  function changed() {
    const filtered = activeFilters();
    const sorted = sort.value!=='default';
    byId('new-view').hidden = !filtered && !sorted;
    byId('reset-filters').hidden = !filtered && !sorted;
    byId('more-filters').classList.toggle('applied', Boolean(byId('status').value || byId('overlap').checked));
  }
  function apply(view) {
    if (undo.hidden) message('');
    sort.value = view?.sort || 'default';
    applyFields(view || {});
    remember(view?.label || '');
    changed();
    if (view && fields.some(f=>unavailable(f) && view[f.id] && view[f.id]!=='0')) {
      message('This list skips filters that are unavailable here.');
    }
  }
  function reset() {
    apply(null);
    q.focus();
  }
  byId('reset-filters').onclick = byId('clear').onclick = reset;
  function edited() {
    if (selected) remember('');
    if (undo.hidden) message('');
    changed();
  }
  for (const f of fields) f.addEventListener(f===q?'input':'change',edited);
  sort.addEventListener('change',edited);
  document.addEventListener('groupschanged',changed);
  function edit(mode, view) {
    close();
    trigger.focus();
    const rename = mode==='Rename', update = mode==='Update';
    const data = rename ? view : settings();
    const labels = describe(data);
    byId('view-title').textContent = mode+' view';
    byId('save').textContent = mode;
    error.textContent = '';
    name.readOnly = update;
    const suggested = labels.filter(s=>![sort.options[0].text,'Standard rows'].includes(s)).join(' · ');
    name.value = view?.label || suggested.slice(0,name.maxLength);
    byId('view-summary').replaceChildren(...labels.map(text=>{
      const chip = document.createElement('span');
      chip.textContent = text;
      return chip;
    }));
    byId('save-form').onsubmit = event=>{
      event.preventDefault();
      const label = name.value.trim();
      if (!label || views.some(v=>v!==view && v.label.toLowerCase()===label.toLowerCase())) {
        error.textContent = 'Enter a unique name.';
        name.focus();
        return;
      }
      const entry = {...data,label};
      const next = view ? views.map(v=>v===view ? entry : v) : [...views,entry];
      if (!persist(next,rename && selected!==view.label ? selected : label)) return;
      modal.close();
      message('“'+label+'” '+({Save:'saved',Rename:'renamed',Update:'updated'})[mode]+'.');
      changed();
      trigger.focus();
    };
    modal.showModal();
    if (!update) name.select();
  }
  byId('cancel-view').onclick = ()=>modal.close();
  name.oninput = ()=>{ error.textContent=''; };
  byId('new-view').onclick = ()=>edit('Save');
  function remove(view) {
    const index = views.indexOf(view), wasActive = selected===view.label;
    if (!persist(views.filter(v=>v!==view),wasActive?'':selected)) return;
    close();
    trigger.focus();
    changed();
    message('“'+view.label+'” deleted.',()=>{
      const next = views.slice();
      next.splice(index,0,view);
      const same = Object.entries(settings()).every(([k,v])=>view[k]===v);
      if (!persist(next,wasActive && same ? view.label : selected)) return;
      message('“'+view.label+'” restored.');
      trigger.focus();
    });
  }
  function showViews() {
    byId('preset-count').textContent = views.length ? '('+views.length+')' : '';
    const list = byId('saved');
    list.replaceChildren();
    if (!views.length) list.textContent = 'No saved views yet. Choose your filters or layout, then select Save view.';
    for (const view of views) {
      const row = document.createElement('div'), actions = document.createElement('div');
      const active = selected===view.label;
      shortcut(row,(active?'✓ ':'')+view.label,()=>{
        close();
        apply(view);
        trigger.focus();
      });
      row.firstChild.title = describe(view).join(' · ');
      row.firstChild.setAttribute('aria-pressed',String(active));
      actions.className = 'view-actions';
      actions.hidden = true;
      shortcut(row,'•••',()=>{
        const open = actions.hidden;
        for (const other of list.querySelectorAll('.view-actions')) {
          other.hidden = true;
          other.previousElementSibling.setAttribute('aria-expanded','false');
        }
        actions.hidden = !open;
        actions.previousElementSibling.setAttribute('aria-expanded',String(open));
      });
      row.lastChild.setAttribute('aria-label','Manage '+view.label);
      row.lastChild.setAttribute('aria-expanded','false');
      shortcut(actions,'Rename',()=>edit('Rename',view));
      shortcut(actions,'Update',()=>edit('Update',view));
      shortcut(actions,'Delete',()=>remove(view));
      row.append(actions);
      list.append(row);
    }
  }
  document.addEventListener('click',event=>{
    if (!panel.hidden && !event.target.closest('.view-picker')) close();
    if (!event.target.closest('.filter-picker')) disclose(byId('more-filters'),false);
  });
  const last = views.find(view=>view.label===selected);
  if (last) apply(last);
  else { selected=''; showViews(); changed(); }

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

// The time since a moment, in whole minutes, and its text: "5 min", "2 h 5 min".
function minutesSince(seconds) { return Math.floor((Date.now()/1000 - seconds)/60); }
function ageText(mins) { return mins < 60 ? mins+' min' : Math.floor(mins/60)+' h '+(mins%60)+' min'; }

function tick() {
  for (const el of document.querySelectorAll('#results .since,#results [data-time],#pr-refresh time')) {
    const mins = minutesSince(Number(el.dataset.t || el.dataset.time));
    const age = mins < 1 ? 'Just now' : ageText(mins);
    if (el.closest('#pr-refresh')) el.textContent = mins < 1 ? 'Updated just now' : 'Updated '+age+' ago';
    else el.textContent = el.classList.contains('since') ? ' · '+age : age;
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
let reviewBusy = false;
const paused = () => reviewBusy || document.hidden || getSelection().toString() || document.querySelector('.more[open],dialog[open]');
function updateList(page) {
  const focused = document.activeElement;
  const session = focused.closest('[data-session]')?.dataset.session;
  const rows = [...results.querySelectorAll('[data-session]')];
  const anchor = rows.find(row => visibleSession(row) && row.getBoundingClientRect().bottom > 0);
  const cardKey = row => JSON.stringify([row.closest('[data-key]')?.dataset.key,row.dataset.session]);
  const expanded = new Map(rows.map(row=>[cardKey(row),
    [...row.querySelectorAll('details[open]')].map(d=>d.className)]));
  const oldGroups = new Map([...groups()].map(d => [d.dataset.key,d.open]));
  const top = anchor?.getBoundingClientRect().top;
  for (const id of ['links','health','usage','results']) {
    const target = byId(id), incoming = page.getElementById(id);
    if (id === 'links') target.dataset.available = incoming.dataset.available;
    if (!target.isEqualNode(incoming)) target.replaceChildren(...incoming.childNodes);
  }
  if (group === 'prs') {
    for (const selector of ['.page-heading h1','#pr-refresh']) {
      const current = document.querySelector(selector), next = page.querySelector(selector);
      if (!current.isEqualNode(next)) current.replaceWith(next);
    }
  }
  if (!focused.isConnected && focused.matches('#refresh-prs,#retry-github')) {
    byId(focused.id)?.focus({preventScroll:true});
  }
  const picker = page.getElementById('proj');
  if (picker.value !== proj.value) { location.reload(); return; }
  projectName.textContent = page.getElementById('proj-name').textContent;
  projectList.dataset.projects = page.getElementById('proj-list').dataset.projects;
  updateFilters();
  restoreGroups();
  filter();
  for (const d of groups()) {
    if (oldGroups.has(d.dataset.key)) d.open = oldGroups.get(d.dataset.key);
  }
  tick();
  document.dispatchEvent(new Event('groupschanged'));
  for (const row of results.querySelectorAll('[data-session]')) {
    const opened = expanded.get(cardKey(row)) || [];
    for (const d of row.querySelectorAll('details')) {
      if (opened.includes(d.className)) d.open = true;
    }
    if (row.dataset.session === anchor?.dataset.session && window.scrollY > 0 && row.offsetHeight) {
      window.scrollBy(0, row.getBoundingClientRect().top-top);
    }
    if (row.dataset.session === session && !focused.isConnected) {
      const target = focused.matches('summary') && focused.parentElement.className ? '.'+CSS.escape(focused.parentElement.className)+'>summary' :
        focused.matches('.favorite') ? '.favorite' : focused.matches('button') ? '.inspect' : '.latest';
      row.querySelector(target)?.focus({preventScroll:true});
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

byId('workspace').addEventListener('click', async event => {
  const button = event.target.closest('#retry-github,#refresh-prs');
  if (!button || button.hasAttribute('aria-disabled')) return;
  button.setAttribute('aria-disabled', 'true');
  const retry = button.id === 'retry-github';
  button.textContent = retry ? 'Retrying…' : 'Refreshing…';
  try {
    const response = await fetch('/'+button.id, {method:'POST'});
    if (!response.ok) throw Error('HTTP '+response.status);
    tabs.dataset.version = '';
    await refresh();
  } catch {
    button.removeAttribute('aria-disabled');
    button.textContent = retry ? 'Request failed. Retry now' : 'Request failed. Refresh';
  }
});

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
    const row = link.closest('[data-session]');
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
async function loadPreview(url, live = false, preferred = 'Conversation') {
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
    const active = live ? conversation.querySelector('.pane-nav [aria-pressed=true]')?.textContent : preferred;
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
  const link = target.closest('[data-session]').querySelector('.latest');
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
  const entries = [...document.querySelectorAll('#links a,#settings-link')].map(a => ['Page',a.title,a.href]);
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
    note = 'Sessions in '+projectName.textContent;
  } catch { note = 'Could not load sessions'; }
  if (quick.oninput === paint) paint();
}
byId('search-button').onclick = quickSearch;
byId('cancel-search').onclick = () => dialog.close();
document.addEventListener('keydown', e => {
  if (byId('view-dialog')?.open) return;
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault();
    quickSearch();
    return;
  }
  if (dialog.open && e.key === 'Enter' && e.target === quick) matches.firstChild?.click();
  if (!['ArrowDown','ArrowUp'].includes(e.key)) return;
  if (!dialog.open && e.target === byId('close-preview') && !mobilePreview.matches) {
    const links = [...results.querySelectorAll('.latest')].filter(visibleSession);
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
  const links = [...document.querySelectorAll(dialog.open ? '#matches a' : '#results .latest')].filter(visibleSession);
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

function setupDivider(id, unit, step) {
  const handle = byId(id);
  const initial = Number(handle.getAttribute('aria-valuenow'));
  const min = Number(handle.getAttribute('aria-valuemin'));
  const max = Number(handle.getAttribute('aria-valuemax'));
  const direction = unit === '%' ? -1 : 1;
  let value, drag;
  function setWidth(width, save=true) {
    value = Math.max(min, Math.min(max, Math.round(width)));
    document.documentElement.style.setProperty('--'+id, value+unit);
    handle.setAttribute('aria-valuenow', value);
    handle.setAttribute('aria-valuetext', value+unit);
    if (save) {
      try { localStorage.setItem(id, String(value)); } catch {}
    }
  }
  handle.title = 'Drag or use the arrow keys to resize. Double-click to reset.';
  setWidth(stored(localStorage, id, initial), false);
  handle.onpointerdown = event => {
    if (event.button !== 0 || !event.isPrimary || drag) return;
    handle.setPointerCapture(event.pointerId);
    drag = {id:event.pointerId, x:event.clientX, start:value,
      scale:unit === '%' ? -100 / handle.parentElement.clientWidth : 1};
    handle.classList.add('dragging');
  };
  handle.onpointermove = event => {
    if (drag?.id === event.pointerId) setWidth(drag.start + (event.clientX-drag.x)*drag.scale, false);
  };
  handle.onlostpointercapture = event => {
    if (drag?.id !== event.pointerId) return;
    drag = null;
    handle.classList.remove('dragging');
    setWidth(value);
  };
  handle.ondblclick = () => setWidth(initial);
  handle.onkeydown = event => {
    const widths = {ArrowLeft:value-direction*step, ArrowRight:value+direction*step,
                    Home:min, End:max, Enter:initial};
    if (!Object.hasOwn(widths,event.key)) return;
    event.preventDefault();
    setWidth(widths[event.key]);
  };
}
setupDivider('nav-width','px',10);
setupDivider('pane-width','%',1);


function updateComparison(group) {
  const panel = group.querySelector('.comparison');
  const button = group.querySelector('.compare');
  const rows = [...group.querySelectorAll('[data-session]:not([hidden])')];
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
    const question = row.querySelector('.card-note,.card-context');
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
function visibleSession(element) {
  return !element.closest('[hidden],details[data-key]:not([open])') && element.offsetHeight > 0;
}

function movePreview(step) {
  const urls = [...new Set([...results.querySelectorAll('[data-session]:not([hidden]) .latest')].filter(visibleSession).map(a=>a.href))];
  const index = urls.indexOf(full.href);
  if (index < 0) return;
  loadPreview(urls[(index+step+urls.length)%urls.length],false,conversation.querySelector('[data-pane]')?.dataset.pane);
}
byId('previous').onclick=()=>movePreview(-1);
byId('next').onclick=()=>movePreview(1);

function refreshFavorites() {
  favorites = savedSet('favorites');
  updateFilters();
  filter();
}
window.addEventListener('storage', event=>{
  if (event.key === 'favorites' || event.key === null) refreshFavorites();
});
window.addEventListener('pageshow', event=>{ if (event.persisted) refreshFavorites(); });
function flip(set, key, value) {
  if (set.has(value)) set.delete(value); else set.add(value);
  try { localStorage.setItem(key,JSON.stringify([...set])); } catch {}
  if (key === 'favorites' && group === 'favorites') { updateFilters(); filter(); }
  else organizeRows();
}
function shortcut(container, text, click) {
  const button=document.createElement('button');
  button.className='alt';
  button.textContent=text;
  button.onclick=click;
  container.append(button);
}
function organizeRows() {
  const total = JSON.parse(byId('links').dataset.available).filter(key=>favorites.has(key)).length;
  const badge = byId('favorite-count');
  badge.textContent = total;
  badge.closest('a').setAttribute('aria-label','Favorites ('+total+')');
  if (group === 'favorites') {
    byId('favorite-list').hidden = !total;
    byId('no-favorites').hidden = !!total;
  }
  const rows=[...results.querySelectorAll('[data-session]')].filter(eligible);
  rows.forEach((row,index)=>{
    row.dataset.initial??=index;
    const button=row.querySelector('.favorite');
    const on=favorites.has(row.dataset.session);
    button.setAttribute('aria-label','Favorite session · '+row.querySelector('.latest').textContent);
    button.textContent=on?'★':'☆';
    button.setAttribute('aria-pressed',String(on));
    button.onclick=()=>{
      flip(favorites,'favorites',row.dataset.session);
      if (!row.hidden) button.focus();
      else (results.querySelector('[data-session]:not([hidden]) .favorite') || q).focus();
    };
  });
  if (!byId('sort-order')) return;
  const count=list=>new Set(list.map(r=>r.dataset.session)).size;
  const available=count(rows), visible=count(rows.filter(r=>!r.hidden));
  byId('matches-count').textContent=visible===available ? ' ('+available+')' : ' ('+visible+' of '+available+')';
  byId('sort-order').hidden=visible<2;
  byId('matches-count').dataset.visible=visible;
  const chips=byId('chips');
  chips.replaceChildren();
  for(const field of fields) {
    if(field.type==='checkbox'?!field.checked:!field.value) continue;
    const label=field===q?q.value:field.selectedOptions?.[0]?.text||'File overlaps';
    shortcut(chips,label+' ×',()=>{
      if(field.type==='checkbox')field.checked=false;
      else field.value='';
      field.dispatchEvent(new Event(field===q?'input':'change'));
      (field.closest('#extra-filters') ? byId('more-filters') : field).focus();
    });
  }
  const mode=byId('sort-order').value;
  const rank=d=>({
    active:Number(d.state!=='active'),wait:d.state==='waiting'?Number(d.ts):Infinity,
    tokens:-Number(d.tokens),favorite:Number(!favorites.has(d.session)),default:0
  })[mode];
  for(const body of new Set(rows.map(r=>r.parentElement))) {
    const ordered=[...body.children].sort((a,b)=>rank(a.dataset)-rank(b.dataset)||a.dataset.initial-b.dataset.initial);
    ordered.forEach((row,i)=>{if(body.children[i]!==row)body.insertBefore(row,body.children[i]);});
  }
}
if (group === 'favorites') filter(); else organizeRows();
if(byId('sort-order')) {
  byId('sort-order').onchange=organizeRows;
  setupViews();
  document.addEventListener('keydown',event=>{
    if(dialog.open||event.ctrlKey||event.metaKey||event.altKey||!['j','k'].includes(event.key)||
       event.target.closest('input,textarea,select,[contenteditable],dialog'))return;
    const step=event.key==='j'?1:-1;
    if(!preview.hidden)return movePreview(step);
    const links=[...results.querySelectorAll('.latest')].filter(visibleSession);
    const current=links.indexOf(document.activeElement.closest('[data-session]')?.querySelector('.latest'));
    links[current<0?0:(current+step+links.length)%links.length]?.focus();
  });
}

if (group === 'review') setupReviewQueue();

function setupReviewQueue() {
  const bulk = byId('mark-all'), undo = byId('undo-review'), status = byId('review-status');
  const toggle = byId('toggle-filters'), filters = byId('filters');
  const rows = () => [...results.querySelectorAll('.session-card')];
  const visible = () => rows().filter(visibleSession);
  const stamp = row => row.querySelector('[name=stamp]').value;
  const link = row => row.querySelector('.latest');
  const selected = () => rows().find(row => !preview.hidden && link(row).href === full.href);
  let done = 0, last = null, expanded = false;
  // Decided once: a queue that crosses three sessions must not move the rows under the pointer.
  const short = new Set(rows().map(row => row.dataset.session)).size < 4;

  function sync() {
    const total = new Set(rows().map(row => row.dataset.session)).size;
    const count = new Set(visible().map(row => row.dataset.session)).size;
    const progress = byId('review-progress');
    progress.max = done + total || 1;
    progress.value = done;
    progress.hidden = !done && !total;
    byId('review-count').textContent = done || total ? done+' of '+(done+total)+' handled' : '';
    bulk.hidden = count < 2;
    bulk.textContent = 'Mark all reviewed ('+count+')';
    undo.hidden = !last;
    toggle.hidden = !short || activeFilters();
    filters.hidden = !toggle.hidden && !expanded;
    toggle.setAttribute('aria-expanded', String(!filters.hidden));
    toggle.textContent = filters.hidden ? 'Search and filters' : 'Hide filters';
  }
  toggle.onclick = () => {
    expanded = !expanded;
    sync();
    if (expanded) q.focus();
  };
  document.addEventListener('groupschanged', sync);
  results.addEventListener('toggle', e => { if (e.target.matches('details[data-key]')) sync(); }, true);
  sync();

  async function decide(decision, items) {
    if (reviewBusy || (!items && !last)) return;
    const targets = items ? Object.fromEntries(items.map(row => [row.dataset.session, stamp(row)])) : last.targets;
    const count = Object.keys(targets).length;
    const current = visible(), index = current.indexOf(items?.[0]);
    const remaining = current.filter(row => !Object.hasOwn(targets, row.dataset.session));
    const next = remaining[index] || remaining.at(-1);
    const top = items?.[0]?.getBoundingClientRect().top;
    const shown = selected();
    const advance = shown && items && Object.hasOwn(targets,shown.dataset.session);
    const pane = conversation.querySelector('[data-pane]')?.dataset.pane;
    reviewBusy = true;
    status.textContent = 'Saving…';
    try {
      const response = await fetch('/review-batch', {method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({targets,decision})});
      if (response.ok) {
        done += items ? count : -count;
        last = items ? {targets,decision} : null;
        const action = !items ? 'restored' : decision === 'later' ? 'set aside for later' : 'marked reviewed';
        status.textContent = count+' session'+(count===1?'':'s')+' '+action+'.';
      } else if (response.status === 409) {
        status.textContent = 'The queue changed. Check the sessions and try again.';
        if (!items) last = null;
      } else throw Error();
      const page = parsePage(await readPage(location.pathname+location.search));
      updateList(page);
      if (!response.ok) return;
      const target = visible().find(row => items ? row.dataset.session === next?.dataset.session :
        Object.hasOwn(targets,row.dataset.session));
      if (target) {
        if (window.scrollY && top !== undefined) window.scrollBy(0,target.getBoundingClientRect().top-Math.max(8,top));
        link(target).focus({preventScroll:true});
        if (advance && preview.hidden) loadPreview(link(target).href,false,pane);
      } else if (last) undo.focus({preventScroll:true});
    } catch {
      status.textContent = 'Could not verify the queue. Refresh to check the result.';
    } finally {
      reviewBusy = false;
      sync();
    }
  }
  bulk.onclick = () => {
    const items = visible();
    const count = new Set(items.map(row => row.dataset.session)).size;
    if (count > 1 && confirm('Mark all '+count+' visible sessions as reviewed? Hidden sessions will stay in the queue.')) {
      decide('reviewed',items);
    }
  };
  undo.onclick = () => { if (last) decide('undo-'+last.decision); };
  results.addEventListener('click', event => {
    const button = event.target.closest('button[data-review]');
    if (!button) return;
    const row = button.closest('.session-card');
    if (button.dataset.review === 'preview') loadPreview(link(row).href,false,'Changes');
    else decide(button.dataset.review,[row]);
  });
  preview.addEventListener('submit', event => {
    const form = event.target;
    const path = event.submitter?.getAttribute('formaction') || form.getAttribute('action');
    if (!['/reviewed','/later'].includes(path)) return;
    event.preventDefault();
    const row = selected(), fields = new FormData(form);
    if (!row || stamp(row) !== fields.get('stamp') ||
        row.dataset.session !== fields.get('tool')+':'+fields.get('id')) {
      status.textContent = 'The session changed. Reopen the preview.';
      return;
    }
    decide(path.slice(1),[row]);
  });
  document.addEventListener('keydown', event => {
    if (!event.shiftKey || event.ctrlKey || event.metaKey || event.altKey || event.repeat ||
        document.querySelector('dialog[open],.more[open]') ||
        event.target.closest('input,textarea,select,[contenteditable]')) return;
    const row = event.target.closest('.session-card') || (preview.contains(event.target) && selected());
    if (!row || !visibleSession(row) || !['R','L'].includes(event.key)) return;
    event.preventDefault();
    decide(event.key === 'R' ? 'reviewed' : 'later',[row]);
  });
}
