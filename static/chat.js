// A chat's page: keep the turns you opened or closed, and reload when the chat changes (checked every 2 s).
(()=>{if(!document.getElementById('transcript'))return;
const KEY='turns:'+location.search;const saved=stored(sessionStorage,KEY,{});
for(const d of document.querySelectorAll('details.turn')){if(d.dataset.key in saved)d.open=saved[d.dataset.key];
d.addEventListener('toggle',()=>{if(d.hasAttribute('data-before'))return;saved[d.dataset.key]=d.open;sessionStorage.setItem(KEY,JSON.stringify(saved));});}
const shown=document.querySelector('.bar[data-version]').dataset.version;
setInterval(async()=>{if(document.querySelector('.turn-search').value||document.visibilityState!=='visible'||getSelection().toString())return;
try{const v=await(await fetch('/version'+location.search,{cache:'no-store'})).text();if(v!==shown&&v!=='gone')location.reload();}catch(e){}},2000);})();

document.addEventListener('click',async event=>{
  const button=event.target.closest('.resume');
  if(!button)return;
  try {
    await navigator.clipboard.writeText(button.dataset.command);
    button.textContent='Copied';
  } catch {
    const code=document.createElement('code');
    code.textContent=button.dataset.command;
    button.replaceWith(code);
    getSelection().selectAllChildren(code);
  }
});
function searchTurns(field) {
  const article=field.closest('article');
  const term=field.value.trim().toLowerCase();
  let count=0;
  for(const turn of article.querySelectorAll('.turn')) {
    if(term && !turn.hasAttribute('data-before')) turn.dataset.before=String(turn.open);
    turn.hidden=!!term&&!turn.textContent.toLowerCase().includes(term);
    if(!turn.hidden) count++;
    if(term) turn.open=!turn.hidden;
    else if(turn.hasAttribute('data-before')) {
      turn.open=turn.dataset.before==='true';
      delete turn.dataset.before;
    }
  }
  article.querySelector('.hits').textContent=term?count+' matching turns':'';
}
document.addEventListener('input',event=>{
  if(event.target.matches('.turn-search'))searchTurns(event.target);
});
