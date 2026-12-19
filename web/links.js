// A host checks the real resource in their browser before changing the room.
// A guest never contacts an external host until explicitly accepting this source.
let linkPending = null, linkTimer, checkVideo, acceptedId, disposePlayer;
let approvedUrl = null, disposeCheck = null;
const urlField = $('filmUrl');
const linkMessage = 'Не удалось воспроизвести видео. Нужна прямая ссылка, а не страница сайта. Проверьте доступ и формат.';

function attachMovie(target, source) {
  let engine, closed=false;
  const native = ()=>{ target.src=source.src; target.load(); };
  const fail=()=>{
    if (closed) return;
    if (target!==video) return rejectLink('media');
    notice('Не удалось открыть поток. Проверьте ссылку и доступ к видео.');
  };
  if (source.format==='hls') {
    // Lazy local module. Play without third-party scripts or an external proxy.
    import('/static/vendor/hls-1.7.5.min.mjs').then(({default:Hls})=>{
      if (closed) return;
      if (!Hls.isSupported()) {
        if (target.canPlayType('application/vnd.apple.mpegurl')) native();
        else fail();
        return;
      }
      engine=new Hls({enableWorker:false, maxBufferLength:target===video?30:4,
        xhrSetup(xhr,url) {
          const parsed=new URL(url);
          if (parsed.protocol!=='https:' || parsed.username || parsed.password || parsed.port)
            throw Error('Only HTTPS media is allowed');
          xhr.withCredentials=false;
        }
      });
      engine.on(Hls.Events.ERROR,(_,data)=>{if(data.fatal) fail();});
      engine.on(Hls.Events.LEVEL_LOADED,(_,data)=>{if(data.details.live) fail();});
      engine.loadSource(source.src);
      engine.attachMedia(target);
    }).catch(fail);
  } else native();
  return ()=>{
    closed=true;engine?.destroy();
    target.removeAttribute('src');target.load();
  };
}
function releaseCheck() {
  clearTimeout(linkTimer);
  if (!checkVideo) return;
  checkVideo.onloadedmetadata = checkVideo.onerror = null;
  disposeCheck?.();disposeCheck=null;
  checkVideo = null;
}
function linkBusy(busy) {
  $('openUrl').disabled = busy || !!upload;
  $('openUrl').textContent = busy ? 'Проверяем…' : 'Смотреть';
  urlField.readOnly = busy;
  for (const id of ['demo','trailer','file','publish']) $(id).disabled = busy || !!upload;
}
function clearLink(message='') {
  releaseCheck();
  linkPending = null;
  linkBusy(false);
  $('urlError').textContent = message;
  $('urlError').hidden = !message;
}
function rejectLink(reason) {
  if (!linkPending) return;
  approvedUrl = null;
  clearLink(({host:'Выбирать фильм может только ведущий.', busy:'Дождитесь загрузки файла.',
    url:'Нужна прямая HTTPS-ссылка с публичным доменом, без логина, пароля и фрагмента #.'})[reason] || linkMessage);
}
$('urlForm').onsubmit = e => {
  e.preventDefault();
  if (!online() || host !== me || upload || linkPending) return;
  const url = urlField.value.trim();
  if (!url) { urlField.focus(); return; }
  resetSource();clearLink();
  linkPending = url;
  linkBusy(true);
  send({type:'link_check',url});
  linkTimer = setTimeout(()=>clearLink('Видео не ответило за 25 секунд. Проверьте ссылку.'),25000);
};
function probeLink(source) {
  if (!linkPending || source.src !== linkPending || !modal.open || $('choosePanel').hidden) return;
  const test = checkVideo = document.createElement('video');
  test.muted=true;test.playsInline=true;test.preload='metadata';
  test.onerror = ()=>rejectLink('media');
  test.onloadedmetadata = ()=>{
    if (test!==checkVideo) return;
    if (!test.videoWidth || !Number.isFinite(test.duration) || test.duration<=0) return rejectLink('media');
    if (!online() || me!==host) return rejectLink('host');
    releaseCheck();
    approvedUrl=source.src;
    send({type:'link',url:source.src});
    linkTimer=setTimeout(()=>rejectLink('media'),8000);
  };
  disposeCheck=attachMovie(test,source);
}
function openLink(source) {
  const domain = new URL(source.src).hostname;
  $('meta').textContent = `По ссылке · ${domain}`;
  if (approvedUrl===source.src && linkPending===source.src && me===host) {
    acceptedId=source.id;approvedUrl=null;
    clearLink();modal.close();
  }
  if (acceptedId!==source.id) {
    // Never carry a pointer press or keyboard focus over to a different source.
    const old = $('acceptLink'), button = old.cloneNode(true);
    old.replaceWith(button);
    // A touch release can be retargeted to the new button even without a press on it.
    let pressed = false;
    button.onpointerdown=()=>{ pressed=true; };
    button.onpointercancel=()=>{ pressed=false; };
    button.onkeydown=e=>{ if (e.code==='Space') e.stopPropagation(); };
    button.onclick=e=>{
      if ((e.pointerType || e.detail) && !pressed) return;
      if (!online() || !button.isConnected || $('externalPrompt').hidden || clock.source.id!==source.id) return;
      acceptedId=source.id;
      loadSource(source);
      if (clock.playing && source.format!=='hls') localPlay();
    };
    $('externalDomain').textContent=domain;
    $('externalPrompt').hidden=false;
    $('mainPlay').hidden=true;
    return;
  }
  disposePlayer=attachMovie(video,source);
}
modal.addEventListener('close',()=>{
  if (linkPending) clearLink();
  urlField.value='';$('urlError').hidden=true;
  approvedUrl=null;
});
