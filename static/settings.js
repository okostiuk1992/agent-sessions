// Settings page behavior.
(()=>{
// Switches: native <input switch> where the browser has it (Safari); elsewhere role=switch and CSS draw one.
if(!('switch' in HTMLInputElement.prototype)){document.documentElement.classList.add('no-switch');
for(const s of document.querySelectorAll('input[switch]'))s.setAttribute('role','switch');}

// This browser: on/off, test, and its column of switches, kept in localStorage and saved at once.
const state=document.getElementById('bn-state'),chip=document.getElementById('bn-chip');
const permission=()=>'Notification' in window?Notification.permission:'unsupported';
function show(){const p=permission(),on=localStorage.getItem('notify')==='on'&&p==='granted';
state.textContent=p==='unsupported'?'This browser cannot show notifications.':p==='denied'?'Blocked: allow notifications for this site in the browser’s settings, then turn them on here.':on?'On in this browser.':'Off in this browser.';
state.className='state '+(on?'on':p==='denied'?'warn':'');
chip.textContent=on?'On':p==='denied'?'Blocked':'Off';chip.className='chip '+(on?'on':p==='denied'?'warn':'off');}
document.getElementById('bn-on').onclick=()=>Notification.requestPermission().then(p=>{if(p==='granted')localStorage.setItem('notify','on');show();});
document.getElementById('bn-off').onclick=()=>{localStorage.setItem('notify','off');show();};
document.getElementById('bn-test').onclick=()=>{if(permission()==='granted')new Notification('Agent sessions',{body:'Test: notifications in this browser work'});else show();};
const kinds=JSON.parse(localStorage.getItem('notify-kinds')||'null'),boxes=[...document.querySelectorAll('.bn-kind')];
for(const b of boxes){b.checked=!kinds||kinds.includes(b.value);
b.onchange=()=>localStorage.setItem('notify-kinds',JSON.stringify(boxes.filter(x=>x.checked).map(x=>x.value)));}
show();

// The phone: a random topic, copy it, and a dim phone column while no topic is set.
const form=document.getElementById('settings'),topic=document.getElementById('topic');
const dim=()=>form.classList.toggle('phone-off',!topic.value.trim());
document.getElementById('new-topic').onclick=()=>{topic.value='agent-sessions-'+[...crypto.getRandomValues(new Uint8Array(10))].map(b=>b.toString(16).padStart(2,'0')).join('');form.dispatchEvent(new Event('input'));};
const copy=document.getElementById('copy-topic');
copy.onclick=()=>navigator.clipboard.writeText(topic.value).then(()=>{copy.textContent='Copied';setTimeout(()=>copy.textContent='Copy',1500);});
dim();

// Unsaved changes: a bar to save or discard, and a warning before leaving the page.
const bar=document.getElementById('savebar'),start=new URLSearchParams(new FormData(form)).toString();
let leaving=false;const dirty=()=>new URLSearchParams(new FormData(form)).toString()!==start;
form.addEventListener('input',()=>{bar.hidden=!dirty();dim();});form.addEventListener('change',()=>{bar.hidden=!dirty();});
form.addEventListener('submit',()=>{leaving=true;});
document.getElementById('discard').onclick=()=>{leaving=true;location.reload();};
addEventListener('beforeunload',e=>{if(!leaving&&dirty())e.preventDefault();});
})();
