// A chat's page: keep the turns you opened or closed, and reload when the chat changes (checked every 2 s).
(()=>{const KEY='turns:'+location.search;const saved=JSON.parse(sessionStorage.getItem(KEY)||'{}');
for(const d of document.querySelectorAll('details.turn')){if(d.dataset.key in saved)d.open=saved[d.dataset.key];
d.addEventListener('toggle',()=>{saved[d.dataset.key]=d.open;sessionStorage.setItem(KEY,JSON.stringify(saved));});}
const shown=document.querySelector('.bar[data-version]').dataset.version;
setInterval(async()=>{if(document.visibilityState!=='visible'||getSelection().toString())return;
try{const v=await(await fetch('/version'+location.search,{cache:'no-store'})).text();if(v!==shown&&v!=='gone')location.reload();}catch(e){}},2000);})();
