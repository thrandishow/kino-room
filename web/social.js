let newMessages = 0, selectedIcon = profile.icon;
function scrollChat() {
  const box=$('messages');
  box.scrollTop=box.scrollHeight;
}
function appendMessage(message) {
  const list=$('messages');
  const bottom=list.scrollHeight-list.scrollTop-list.clientHeight<60;
  const li=document.createElement('li');
  li.innerHTML=`${face(message.icon)}<div><b></b><time></time><p></p></div>`;
  li.querySelector('b').textContent=message.name;
  li.querySelector('time').textContent=new Date(message.time).toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'});
  li.querySelector('p').textContent=message.text;
  list.append(li);
  while (list.children.length>80) list.firstChild.remove();
  $('empty').hidden=true;list.hidden=false;
  if ($('chatBody').hidden) $('chatHeading').textContent=`Чат · ${++newMessages}`;
  else if (bottom) scrollChat();
}
function historyUI(messages) {
  $('messages').replaceChildren();
  $('empty').hidden=false;$('messages').hidden=true;
  messages.forEach(appendMessage);scrollChat();
}
$('message').oninput=()=>{$('send').disabled=!online() || !$('message').value.trim();};
$('chatForm').onsubmit=e=>{
  e.preventDefault();
  const text=$('message').value.trim();
  if (!online() || !text) return;
  send({type:'chat',text});$('message').value='';$('send').disabled=true;
  scrollChat();$('message').focus({preventScroll:true});
};
$('collapse').onclick=()=>{
  const closed=$('chatBody').hidden=!$('chatBody').hidden;
  $('collapse').setAttribute('aria-expanded',String(!closed));
  glyph($('collapse'),'down',closed?'Показать чат':'Свернуть чат');
  if (!closed) {newMessages=0;$('chatHeading').textContent='Чат';scrollChat();}
};
$('rename').onclick=()=>{
  $('nameField').value=$('roomName').textContent;
  show('nameForm','Название комнаты');$('nameField').select();
};
$('nameForm').onsubmit=e=>{
  e.preventDefault();const name=$('nameField').value.trim();
  if (!name || !online()) return;
  send({type:'rename',name});modal.close();
};
function drawFaces() {
  $('faces').replaceChildren();
  for (let i=0;i<colors.length;i++) {
    const item=document.createElement('button');
    item.type='button';item.innerHTML=face(i);
    item.setAttribute('aria-label',`Аватар ${i+1}`);
    item.setAttribute('aria-pressed',String(selectedIcon===i));
    item.onclick=()=>{selectedIcon=i;drawFaces();$('faces').children[i].focus();};
    $('faces').append(item);
  }
}
$('profile').onclick=()=>{
  selectedIcon=Number($('myFace').dataset.icon||0);drawFaces();$('nickname').value=$('myFace').dataset.name||profile.name;
  show('profileForm','Мой профиль');$('nickname').select();
};
$('profileForm').onsubmit=e=>{
  e.preventDefault();const name=$('nickname').value.trim();
  if (!name) return;
  profile={name,icon:selectedIcon};
  try {localStorage.setItem('kino:profile',JSON.stringify(profile));}catch{}
  send({type:'profile',...profile});modal.close();
};
$('leave').onclick=()=>{
  leaving=true;clearTimeout(reconnect);stopMic();video.pause();ws?.close();
  changeStatus('offline');problem('Вы вышли из комнаты','Можно подключиться снова или создать новую комнату.');
};
