// "Collapse all" / "Expand all" for every collapsible heading on the page.
(()=>{const b=document.getElementById('collapse');const all=()=>[...document.querySelectorAll('details')];
if(!all().length){b.hidden=true;return;}
const sync=()=>{b.textContent=all().some(d=>d.open)?'Collapse all':'Expand all';};
b.addEventListener('click',()=>{const open=!all().some(d=>d.open);for(const d of all())d.open=open;sync();});
document.addEventListener('toggle',sync,true);sync();})();
