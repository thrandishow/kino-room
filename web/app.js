let ws, me, token, host, reconnect, leaving=false, attempt=0, toastTimer;
let profile = {name:'',icon:null};
try {
  const saved = JSON.parse(localStorage.getItem('kino:profile'));
  if (saved && typeof saved.name==='string' && Number.isInteger(saved.icon) && colors[saved.icon]) profile={name:saved.name.slice(0,24),icon:saved.icon};
} catch { /* private window */ }
$('myFace').innerHTML = face(0);
const modal=$('modal');
function online() { return document.body.dataset.status === 'online' && ws?.readyState === WebSocket.OPEN; }
function send(data) { if (ws?.readyState===WebSocket.OPEN) ws.send(JSON.stringify(data)); }
function toast(text) {
  clearTimeout(toastTimer); $('toast').textContent=text; $('toast').hidden=false;
  toastTimer=setTimeout(()=>$('toast').hidden=true,3500);
}
function show(id,title) {
  for (const section of modal.querySelectorAll(':scope > section,:scope > form')) section.hidden=section.id!==id;
  $('dialogTitle').textContent=title;
  $('close').hidden=id==='problem';
  if (!modal.open) modal.showModal();
}
function problem(title,text) { $('issue').textContent=text; show('problem',title); }
$('soundDone').onclick=$('close').onclick=()=>modal.close();
modal.oncancel=e=>{if (!$('problem').hidden) e.preventDefault();};
modal.onclick=e=>{
  const r=modal.getBoundingClientRect();
  if (e.target===modal && $('problem').hidden && (e.clientX<r.left || e.clientX>r.right || e.clientY<r.top || e.clientY>r.bottom)) modal.close();
};
$('help').onclick=()=>show('helpPanel','Горячие клавиши');
$('credits').onclick=()=>show('about','Синтел');
$('retry').onclick=()=>location.reload();
$('invite').onclick=()=>{
  $('shareUrl').value=location.href;
  $('localHint').hidden=!['localhost','127.0.0.1','[::1]'].includes(location.hostname);
  $('copy').querySelector('span').textContent='Скопировать ссылку';
  show('sharing','Пригласить друзей');
};
$('copy').onclick=async()=>{
  let done=false;
  try {await navigator.clipboard.writeText($('shareUrl').value);done=true;}
  catch { $('shareUrl').select();try {done=document.execCommand('copy');}catch{} }
  $('copy').querySelector('span').textContent=done?'Ссылка скопирована':'Выделите ссылку и скопируйте';
};
function changeStatus(status) {
  document.body.dataset.status=status;
  $('status').textContent=({connecting:'Подключение…',online:'Синхронно',offline:'Нет соединения'})[status];
  for (const id of ['invite','mic','choose','rename','send','play','seek','mainPlay','back','forward']) $(id).disabled=status!=='online';
  $('send').disabled=!online() || !$('message').value.trim();
}
function roster(data) {
  host=data.host;
  $('roomName').textContent=$('roomName').title=data.title;
  document.title=`${data.title} — Киновечер`;
  $('rename').hidden=$('choose').hidden=me!==host;
  $('count').textContent=data.members.length;
  $('members').replaceChildren();
  for (const m of data.members) {
    const li=document.createElement('li');
    li.innerHTML=`<div class="person" id="avatar-${m.id}">${face(m.icon)}</div><span class="who"></span>${m.id===host?`<i class="crown" title="Ведущий">${icon('crown')}</i>`:''}<div class="spacer"></div><i class="mini-mic ${m.mic?'active':''}" title="Микрофон ${m.mic?'включён':'выключен'}">${icon(m.mic?'mic':'micOff')}</i>`;
    const name=li.querySelector('.who');
    name.textContent=m.name;
    if (m.id===me) {
      const self=document.createElement('small');self.textContent=' (вы)';name.append(self);
      $('myFace').innerHTML=face(m.icon);
      $('myFace').dataset.icon=m.icon;
      $('myFace').dataset.name=m.name;
    }
    $('members').append(li);
  }
}
function connect() {
  clearTimeout(reconnect);
  if (leaving) return;
  changeStatus('connecting');
  const socket = new WebSocket(`${location.protocol==='https:'?'wss:':'ws:'}//${location.host}/live`);
  ws=socket;
  ws.binaryType='arraybuffer';
  ws.onopen=()=>send({type:'join',room:location.hash.slice(1),...profile});
  ws.onmessage=e=>{
    if (ws!==socket) return;
    if (typeof e.data!=='string') return receiveVoice(e.data);
    const msg=JSON.parse(e.data);
    if (msg.type==='welcome') {
      me=msg.id; token=msg.token; attempt=0;
      changeStatus('online');roster(msg);applyState(msg.state,true);historyUI(msg.history);
    } else if (msg.type==='members') roster(msg);
    else if (msg.type==='state') applyState(msg);
    else if (msg.type==='chat') appendMessage(msg);
    else if (msg.type==='link_ready') probeLink(msg.source);
    else if (msg.type==='link_error') rejectLink(msg.reason);
  };
  ws.onclose=e=>{
    if (ws!==socket) return;
    changeStatus('offline');video.pause();stopMic();nextStart.clear();upload?.abort();
    if (linkPending) clearLink('Связь прервана. Попробуйте ещё раз.');
    if (leaving) return;
    if (e.code===4404) return problem('Комната не найдена','Ссылка неверна или срок её действия истёк. Создайте новую комнату.');
    if (e.code===4409) return problem('Все места заняты','В комнате уже восемь зрителей. Попробуйте войти позже.');
    if (attempt>6) return problem('Нет связи','Проверьте соединение и попробуйте войти снова.');
    reconnect=setTimeout(connect,Math.min(8000,500*2**attempt++));
  };
}
async function start() {
  if (!location.hash) {
    try {
      const response=await fetch('/api/rooms',{method:'POST'});
      if (!response.ok) throw Error();
      const {id}=await response.json();
      history.replaceState(null,'','#'+id);
    } catch {return problem('Не удалось создать комнату','Проверьте соединение с сервером и обновите страницу.');}
  }
  connect();
}
function ping() {if (online()) send({type:'ping',echo:performance.now()});}
setInterval(ping,3000);
document.addEventListener('visibilitychange',()=>{if (!document.hidden) ping();});
window.addEventListener('hashchange',()=>location.reload());
window.addEventListener('pagehide',()=>{leaving=true;ws?.close();});
window.addEventListener('pageshow',e=>{if(e.persisted) location.reload();});
start();
