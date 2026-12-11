// Browser notifications, when this browser turned them on in Settings: while a tab is open, show each new notice; a click opens it.
(()=>{if(!('Notification' in window))return;
const on=()=>localStorage.getItem('notify')==='on'&&Notification.permission==='granted';
async function poll(){if(!on())return;
try{const last=localStorage.getItem('notify-last');
const r=await(await fetch('/notices'+(last?'?after='+last:''),{cache:'no-store'})).json();
if(!last||+r.latest<+last){localStorage.setItem('notify-last',r.latest);return;}  // first time: count from now
const kinds=JSON.parse(localStorage.getItem('notify-kinds')||'null');
for(const n of r.notices){if(+n.id<=+localStorage.getItem('notify-last'))continue;  // another tab showed it
localStorage.setItem('notify-last',n.id);
if(kinds&&n.kind&&!kinds.includes(n.kind))continue;
const note=new Notification(n.title,{body:n.message,tag:'agent-sessions-'+n.id});
note.onclick=()=>{window.focus();n.url.startsWith('http')?window.open(n.url,'_blank'):location.assign(n.url);note.close();};}
}catch(e){}}
poll();setInterval(poll,3000);})();
