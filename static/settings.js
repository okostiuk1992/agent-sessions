// Settings: browser notifications, kept in this browser (localStorage).
(()=>{const state=document.getElementById('bn-state');
const permission=()=>'Notification' in window?Notification.permission:'unsupported';
function show(){const p=permission();
state.textContent=p==='unsupported'?'This browser cannot show notifications.':p==='denied'?'Blocked: allow notifications for this site in the browser’s settings, then turn them on here.':
localStorage.getItem('notify')==='on'&&p==='granted'?'On in this browser.':'Off in this browser.';}
document.getElementById('bn-on').onclick=()=>Notification.requestPermission().then(p=>{if(p==='granted')localStorage.setItem('notify','on');show();});
document.getElementById('bn-off').onclick=()=>{localStorage.setItem('notify','off');show();};
document.getElementById('bn-test').onclick=()=>{if(permission()==='granted')new Notification('Agent sessions',{body:'Test: browser notifications work'});else show();};
const kinds=JSON.parse(localStorage.getItem('notify-kinds')||'null');
const boxes=[...document.querySelectorAll('.bn-kind')];
for(const b of boxes){b.checked=!kinds||kinds.includes(b.value);
b.onchange=()=>localStorage.setItem('notify-kinds',JSON.stringify(boxes.filter(x=>x.checked).map(x=>x.value)));}
show();})();
