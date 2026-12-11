const q=document.getElementById('q');
const proj=document.getElementById('proj');
// The project choice is kept in a cookie, so every tab and refresh uses it.
proj.addEventListener('change',()=>{
if(proj.value==='__more'){const m=proj.querySelector('[value=__more]');for(const [v,l] of JSON.parse(proj.dataset.more))proj.add(new Option(l,v),m);m.remove();
proj.value=document.cookie.match(/project=([^;]*)/)?decodeURIComponent(RegExp.$1):'';try{proj.showPicker();}catch(e){}return;}
document.cookie='project='+encodeURIComponent(proj.value)+';path=/;max-age=31536000;samesite=strict';location.reload();});
function filter(){const t=q.value.toLowerCase();
for(const r of document.querySelectorAll('tr[data-search]'))r.hidden=!r.dataset.search.includes(t);
for(const d of document.querySelectorAll('details'))d.hidden=!d.querySelector('tr[data-search]:not([hidden])');
if(t)for(const d of document.querySelectorAll('details:not([hidden])'))d.open=true;}
q.addEventListener('input',filter);
// Remember which groups you opened or closed.
const KEY='groups:'+location.search;const saved=JSON.parse(sessionStorage.getItem(KEY)||'{}');
for(const d of document.querySelectorAll('details')){if(d.dataset.key in saved)d.open=saved[d.dataset.key];
d.addEventListener('toggle',()=>{if(!q.value){saved[d.dataset.key]=d.open;sessionStorage.setItem(KEY,JSON.stringify(saved));}});}
// Reload when what the page shows has changed (the server rescans every 5 s), unless you are searching.
const shown=document.querySelector('nav.tabs').dataset.version;
setInterval(async()=>{if(q.value||document.visibilityState!=='visible')return;
try{if(await(await fetch('/version',{cache:'no-store'})).text()!==shown)location.reload();}catch(e){}},2000);
// "Show all projects" on an empty, filtered tab.
for(const a of document.querySelectorAll('[data-reset]'))a.addEventListener('click',e=>{e.preventDefault();document.cookie='project=;path=/;max-age=0;samesite=strict';location.reload();});
// "· 12 min" after each waiting reason, kept current.
const ago=t=>{const m=Math.floor((Date.now()/1000-t)/60);return m<1?'just now':m<60?m+' min':Math.floor(m/60)+' h '+(m%60)+' min';};
const tick=()=>{for(const e of document.querySelectorAll('.since'))e.textContent=' · '+ago(+e.dataset.t);};tick();setInterval(tick,30000);
