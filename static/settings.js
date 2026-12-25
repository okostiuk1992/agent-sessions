// Settings page behavior.
(()=>{
// One section shows at a time. The address picks it (/settings#phone); a save returns to the section it left.
const sections=[...document.querySelectorAll('#settings>section')],tabs=[...document.querySelectorAll('.settings-nav a')];
const names=sections.map(s=>s.id);
function showSection(){const hash=location.hash.slice(1),kept=stored(sessionStorage,'settings-section','');
const name=names.includes(hash)?hash:names.includes(kept)?kept:names[0];
sessionStorage.setItem('settings-section',JSON.stringify(name));
for(const s of sections)s.hidden=s.id!==name;
for(const a of tabs){if(a.hash==='#'+name)a.setAttribute('aria-current','true');else a.removeAttribute('aria-current');}}
addEventListener('hashchange',showSection);showSection();
// A tab changes the section in place: following the link would scroll the tabs out of view.
function openSection(name){history.pushState(null,'','#'+name);showSection();}
for(const a of document.querySelectorAll('.settings-nav a,.phone-hint'))a.onclick=e=>{e.preventDefault();openSection(a.hash.slice(1));};

// The theme: kept in this browser and applied at once.
const shown=document.documentElement.dataset.theme;
document.getElementById('theme-'+(['light','dark'].includes(shown)?shown:'system')).checked=true;
for(const t of document.querySelectorAll('[name=theme]'))t.onchange=()=>{
document.documentElement.dataset.theme=t.value;localStorage.setItem('theme',JSON.stringify(t.value));};

// This browser: on/off, test, and its choice of alerts, kept in localStorage and saved at once.
const state=document.getElementById('bn-state'),chip=document.getElementById('bn-chip');
const permission=()=>'Notification' in window?Notification.permission:'unsupported';
function show(){const p=permission(),on=localStorage.getItem('notify')==='on'&&p==='granted';
state.textContent=p==='unsupported'?'This browser cannot show notifications.':p==='denied'?'Blocked: allow notifications for this site in the browser’s settings, then turn them on here.':on?'On in this browser.':'Off in this browser.';
state.className='state '+(on?'on':p==='denied'?'warn':'');
document.getElementById(on?'bn-on':'bn-off').checked=true;
chip.textContent=on?'On':p==='denied'?'Blocked':'Off';chip.className='chip '+(on?'on':p==='denied'?'warn':'off');}
document.getElementById('bn-on').onchange=()=>Notification.requestPermission().then(p=>{if(p==='granted')localStorage.setItem('notify','on');show();});
document.getElementById('bn-off').onchange=()=>{localStorage.setItem('notify','off');show();};
document.getElementById('bn-test').onclick=()=>{if(permission()==='granted')new Notification('Agent sessions',{body:'Test: notifications in this browser work'});else show();};
const kinds=stored(localStorage,'notify-kinds',null),boxes=[...document.querySelectorAll('.bn-kind')];
for(const b of boxes){b.checked=!kinds||kinds.includes(b.value);
b.onchange=()=>localStorage.setItem('notify-kinds',JSON.stringify(boxes.filter(x=>x.checked).map(x=>x.value)));}
show();

// The phone: a random topic, copy it, and dim Phone buttons while no topic is set.
const form=document.getElementById('settings'),topic=document.getElementById('topic');
const dim=()=>form.classList.toggle('phone-off',!topic.value.trim());
document.getElementById('new-topic').onclick=()=>{topic.value='agent-sessions-'+[...crypto.getRandomValues(new Uint8Array(10))].map(b=>b.toString(16).padStart(2,'0')).join('');form.dispatchEvent(new Event('input'));};
const copy=document.getElementById('copy-topic');
copy.onclick=()=>navigator.clipboard.writeText(topic.value).then(()=>{copy.textContent='Copied';setTimeout(()=>copy.textContent='Copy',1500);});
dim();

// Unsaved changes: a bar to save or discard, and a warning before leaving the page.
const bar=document.getElementById('savebar'),start=new URLSearchParams(new FormData(form)).toString();
let leaving=false;const dirty=()=>new URLSearchParams(new FormData(form)).toString()!==start;
// A tab is marked while its section holds an unsaved change, because that section can be out of sight.
const fields=s=>[...s.querySelectorAll('[name]')].filter(f=>f.form===form).map(f=>f.type==='radio'||f.type==='checkbox'?f.checked:f.value).join('\n');
const first=new Map(sections.map(s=>[s.id,fields(s)]));
function mark(){bar.hidden=!dirty();for(const a of tabs)a.classList.toggle('changed',first.get(a.hash.slice(1))!==fields(document.getElementById(a.hash.slice(1))));}
form.addEventListener('input',()=>{mark();dim();});form.addEventListener('change',mark);
// A field that stops the save can be in a hidden section: show that section, so the browser can point at it.
form.addEventListener('invalid',e=>{if(e.target.closest('section').hidden)openSection(e.target.closest('section').id);},true);
form.addEventListener('submit',()=>{leaving=true;});
document.getElementById('discard').onclick=()=>{leaving=true;location.reload();};
addEventListener('beforeunload',e=>{if(!leaving&&dirty())e.preventDefault();});
})();
