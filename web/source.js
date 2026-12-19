let selection, upload, probe;
const filePicker=$('file');
function fileError(message='') {
  $('fileError').hidden=!message;
  $('fileError').textContent=message;
}
function releaseProbe() {
  if (!probe) return;
  const old=probe;probe=null;
  old.onloadedmetadata=old.onerror=null;
  URL.revokeObjectURL(old.src);old.removeAttribute('src');old.load();
}
function resetSource() {
  releaseProbe();selection=null;filePicker.value='';fileError();
  $('fileTitle').textContent='Выбрать файл';
  $('publish').hidden=true;$('publish').disabled=true;
  $('progress').hidden=true;
}
$('choose').onclick=()=>{
  if (!online() || host!==me) return;
  if (!upload) resetSource();
  show('choosePanel','Выбрать фильм');
  if (!upload) urlField.focus({preventScroll:true});
};
for (const type of ['trailer','demo']) {
  $(type).onclick=()=>{ if (online() && !upload) {send({type});modal.close();} };
}
function verifyFile(file) {
  if (!file || upload || linkPending) return;
  resetSource();
  $('fileTitle').textContent=file.name;
  const ext=file.name.split('.').pop().toLowerCase();
  const mime={mp4:'video/mp4',m4v:'video/mp4',webm:'video/webm'}[ext];
  if (typeof mime!=='string') return fileError('Поддерживаются только файлы MP4 или WebM.');
  if (!file.size || file.size>8*1024**3) return fileError('Выберите непустой файл размером до 8 ГиБ.');
  probe=document.createElement('video');
  probe.preload='metadata';
  probe.onloadedmetadata=()=>{
    const valid=Number.isFinite(probe.duration) && probe.duration>0 && probe.videoWidth>0;
    releaseProbe();
    if (!valid) return fileError('В файле нет доступной видеодорожки.');
    selection={file,mime};
    $('publish').hidden=false;$('publish').disabled=false;
  };
  probe.onerror=()=>{releaseProbe();fileError('Не удалось открыть видео. Попробуйте MP4 с H.264 и AAC или WebM.');};
  probe.src=URL.createObjectURL(file);
}
filePicker.onchange=()=>verifyFile(filePicker.files[0]);
$('drop').ondragover=e=>{e.preventDefault();$('drop').classList.add('over');};
$('drop').ondragleave=()=>$('drop').classList.remove('over');
$('drop').ondrop=e=>{e.preventDefault();$('drop').classList.remove('over');verifyFile(e.dataTransfer.files[0]);};
function markBusy(busy) {
  for (const id of ['demo','trailer','file','publish','filmUrl','openUrl']) $(id).disabled=busy;
  $('progress').hidden=!busy;$('publish').hidden=busy;
  $('choose').lastChild.textContent=busy?'Загрузка…':'Выбрать фильм';
}
$('publish').onclick=()=>{
  if (!selection || upload || !online() || me!==host) return;
  const {file,mime}=selection;
  const xhr=upload=new XMLHttpRequest();
  xhr.open('PUT','/api/film');xhr.responseType='json';
  xhr.setRequestHeader('Content-Type',mime);
  xhr.setRequestHeader('Authorization','Bearer '+token);
  const title=Array.from(file.name.replace(/\.[^.]*$/,'')).slice(0,100).join('');
  xhr.setRequestHeader('X-Title',encodeURIComponent(title));
  markBusy(true);fileError();$('percent').textContent='0%';$('progressBar').value=0;
  xhr.upload.onprogress=e=>{
    if (e.lengthComputable) {
      const p=Math.floor(100*e.loaded/e.total);
      $('percent').textContent=p+'%';$('progressBar').value=p;
    }
  };
  xhr.onloadend=()=>{
    if (upload!==xhr) return;
    upload=null;markBusy(false);
    if (xhr.status===201) {
      resetSource();
      if (!$('choosePanel').hidden) modal.close();
      toast('Фильм доступен всем в комнате');
    } else {
      const msg=xhr.response?.detail || 'Загрузка прервана. Попробуйте снова.';
      if (modal.open && !$('choosePanel').hidden) fileError(msg);else toast(msg);
    }
  };
  xhr.send(file);
};
$('cancelUpload').onclick=()=>upload?.abort();
modal.addEventListener('close',()=>{if (!upload) resetSource();});
window.addEventListener('pagehide',()=>upload?.abort());
