const video = document.querySelector('video');
const stage = $('stage'), seek = $('seek');
let clock, waitingForClick = false, dragging = false, idleTimer, lastVolume = .75;
let cc = true;
const clip = (x,lo,hi) => Math.min(hi, Math.max(x,lo));
function stamp(seconds) {
  if (!Number.isFinite(seconds)) return '–:––';
  const t = Math.max(0, Math.floor(seconds)), h = Math.floor(t/3600);
  return (h ? h + ':' : '') + String(Math.floor(t/60)%60).padStart(h ? 2 : 1, '0') + ':' + String(t%60).padStart(2,'0');
}
function paint(input) { input.style.setProperty('--pct', `${100 * Number(input.value) / (Number(input.max)||1)}%`); }
function timeUI() {
  if (!dragging && Number.isFinite(video.duration)) {
    seek.value = video.currentTime;
    $('elapsed').textContent = stamp(video.currentTime);
    seek.setAttribute('aria-valuetext',stamp(video.currentTime));
    paint(seek);
  }
}
// The native subtitle renderer cannot see our overlay. On a small
// player the space below the central play button is already occupied.
function placeCaptions() {
  const cues = video.querySelector('track')?.track.cues;
  if (!cues) return;
  const line = stage.classList.contains('idle') ? 85 : stage.clientHeight < 380 ? 22 : 66;
  for (const cue of cues) {
    if (cue.line === line) continue;
    cue.snapToLines = false;
    cue.line = line;
  }
}
new ResizeObserver(placeCaptions).observe(stage);
function showControls() {
  if (stage.classList.contains('idle')) {
    stage.classList.remove('idle');
    placeCaptions();
  }
  clearTimeout(idleTimer);
  idleTimer = setTimeout(()=>{
    if (!video.paused && !dragging && !document.querySelector('.controls :focus-visible')) {
      stage.classList.add('idle');
      placeCaptions();
    }
  },2500);
}
function playUI() {
  const paused = video.paused || video.ended;
  stage.classList.toggle('paused',paused);
  $('mainPlay').hidden = !paused || !!video.error || !$('externalPrompt').hidden;
  glyph($('play'),paused ? 'play' : 'pause',paused ? 'Смотреть' : 'Пауза');
  if (!paused || video.currentTime > .01) $('cover').hidden = true;
  showControls();
}
function notice(text='') {
  $('notice').textContent = text;
  $('notice').hidden = !text;
}
function setSubs() {
  if (video.textTracks.length) video.textTracks[0].mode = cc ? 'showing' : 'disabled';
  if (cc) placeCaptions();
  $('captions').setAttribute('aria-pressed',String(cc));
}
function loadSource(source) {
  waitingForClick = dragging = false;
  notice();
  video.pause();
  disposePlayer?.();disposePlayer=null;
  $('externalPrompt').hidden=true;
  video.replaceChildren();
  video.playbackRate = 1;
  const isMovie = source.kind === 'demo', builtIn = isMovie || source.kind === 'trailer';
  $('cover').hidden = !builtIn;
  video.poster = builtIn ? '/static/poster.jpg' : '';
  $('captions').hidden = !isMovie;
  if (isMovie) {
    const track = document.createElement('track');
    track.kind = 'subtitles'; track.srclang = 'ru'; track.src = '/static/ru.vtt'; track.label = 'Русский';
    track.onload = placeCaptions;
    video.append(track); setSubs();
  }
  $('filmTitle').textContent = $('filmTitle').title = source.title;
  $('meta').innerHTML = builtIn ? `2010 <em></em> Фэнтези <em></em> ${isMovie?'Короткометражный фильм':'Трейлер'}` : 'Видео комнаты';
  $('story').hidden = $('credits').hidden = !builtIn;
  $('elapsed').textContent = '0:00'; $('total').textContent = '–:––';
  seek.value = 0;paint(seek);
  if (source.kind === 'link') openLink(source);
  else disposePlayer=attachMovie(video,source);
  playUI();
}
function target() {
  return clock.position + (clock.playing ? (performance.now() - clock.arrived)/1000 : 0);
}
function localPlay() {
  if (video.error) return;
  waitingForClick = false; notice();
  video.play().catch(err=>{
    if (!clock?.playing || err.name === 'AbortError') return;
    waitingForClick = true;
    notice(err.name === 'NotAllowedError' ? 'Нажмите ▶, чтобы присоединиться' : 'Браузер не смог открыть видео');
    playUI();
  });
}
// Synthetic changes to <video> never generate room commands. Only user input does.
function align(force=false) {
  if (!clock || !online() || !$('externalPrompt').hidden || dragging || !Number.isFinite(video.duration) || video.error) return;
  const pos = clip(target(), 0, video.duration);
  const offset = pos - video.currentTime;
  if (!clock.playing) {
    video.pause(); video.playbackRate = 1;
    if (Math.abs(offset) > .035) video.currentTime = pos;
    waitingForClick = false; notice();
  } else {
    if (pos >= video.duration && (video.paused || video.ended)) {
      control(video.duration,false); return;
    }
    if (Math.abs(offset) > (force ? .20 : .85)) {
      video.currentTime = pos; video.playbackRate = 1;
    } else {
      video.playbackRate = Math.abs(offset) > .1 ? 1 + clip(offset*.12,-.06,.06) : 1;
    }
    if (video.paused && !waitingForClick) localPlay();
  }
  timeUI();
}
function applyState(state,initial=false) {
  const now = performance.now();
  if (!initial && state.revision < clock.revision) return;
  const change = !clock || state.source.id !== clock.source.id;
  const jump = initial || change || clock.revision !== state.revision;
  const delay = state.echo === undefined ? 0 : clip((now-state.echo)/2,0,800);
  clock = {...state,arrived:now-delay};
  if (change || initial) resetTimes();
  if (change) loadSource(state.source);
  align(jump);
}
function control(position,playing) {
  if (!clock || !online() || !Number.isFinite(video.duration)) return;
  position = clip(position,0,video.duration);
  if (position === video.duration && playing) playing = false;
  send({type:'control',source:clock.source.id,position,playing});
  clock = {...clock,playing,position,arrived:performance.now()};
  align(true); showControls();
}
function toggle() {
  if (!online() || !clock || !$('externalPrompt').hidden) return;
  if (video.error) {loadSource(clock.source);return;}
  if (clock.playing && video.paused && !video.ended && Number.isFinite(video.duration)) {
    waitingForClick = false; align(true); return;
  }
  if (!Number.isFinite(video.duration)) {
    // Mobile browsers can defer metadata until a real play() gesture. Keep
    // this call in the input handler instead of waiting for loadedmetadata.
    if (!clock.playing) {
      send({type:'control',source:clock.source.id,position:clock.position,playing:true});
      clock={...clock,playing:true,arrived:performance.now()};
    }
    localPlay();notice('Загружаем видео…');return;
  }
  control(video.ended || video.currentTime >= video.duration-.05 ? 0 : video.currentTime,video.paused);
}
function skip(delta) {control(video.currentTime+delta,clock?.playing);}
$('play').onclick = $('mainPlay').onclick = video.onclick = toggle;
$('back').onclick = ()=>skip(-10); $('forward').onclick = ()=>skip(10);
video.onloadedmetadata = ()=>{
  if (!Number.isFinite(video.duration)) return notice('Неверная длительность видео');
  seek.max = video.duration; $('total').textContent = stamp(video.duration);
  notice(); setSubs(); align(true); playUI();
};
video.onplay = video.onpause = playUI;
video.ontimeupdate = timeUI;
video.onseeking = ()=>{ if (video.currentTime > 0) $('cover').hidden = true; };
video.onended = ()=>{ if (clock?.playing) control(video.duration,false); playUI(); };
video.onerror = ()=>{ playUI(); notice('Видео недоступно. Проверьте формат или выберите другой файл.'); };
seek.oninput = ()=>{ dragging = true; paint(seek); $('elapsed').textContent = stamp(+seek.value); showControls(); };
seek.onchange = ()=>{dragging=false;control(+seek.value,clock?.playing);};
seek.onpointercancel = seek.onblur = ()=>{dragging=false;};
seek.onkeydown = e=>{
  if (!['ArrowLeft','ArrowRight','Home','End'].includes(e.key)) return;
  e.preventDefault(); e.stopPropagation();
  if (e.key==='Home') control(0,clock?.playing);
  else if (e.key==='End') control(video.duration,false);
  else skip(e.key==='ArrowRight'?5:-5);
};
function changeVolume() {
  const value = video.muted ? 0 : video.volume;
  $('volume').value = Math.round(value*100); paint($('volume'));
  glyph($('mute'),value?'volume':'quiet',value?'Выключить звук фильма':'Включить звук фильма');
  if (value) lastVolume = value;
}
$('mute').onclick = ()=>{
  if (video.volume===0) {video.volume=lastVolume;video.muted=false;}
  else video.muted=!video.muted;
  changeVolume();
};
$('volume').oninput = ()=>{video.volume=+$('volume').value/100;video.muted=false;changeVolume();};
video.onvolumechange = changeVolume; video.volume = lastVolume; changeVolume();
$('captions').onclick = ()=>{cc=!cc;setSubs();};
$('theater').onclick = ()=>{
  const on = document.body.classList.toggle('theater');
  $('theater').setAttribute('aria-pressed',String(on));
};
function fullUI() {
  const active = document.fullscreenElement || stage.classList.contains('enlarged');
  glyph($('full'),active?'shrink':'full',active?'Свернуть':'На весь экран');
}
$('full').onclick = async()=>{
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else if (stage.classList.contains('enlarged')) stage.classList.remove('enlarged');
    else await stage.requestFullscreen();
  } catch { stage.classList.toggle('enlarged'); }
  fullUI();
};
document.onfullscreenchange = fullUI;
for (const event of ['pointermove','pointerdown','focusin','keydown']) stage.addEventListener(event,showControls);
document.addEventListener('visibilitychange',()=>{if (!document.hidden) align(true);});
document.addEventListener('keydown',e=>{
  if ($('modal').open || e.metaKey || e.ctrlKey || e.altKey || e.target.matches('input,textarea,select')) return;
  const actions = {Space:toggle,ArrowLeft:()=>skip(-5),ArrowRight:()=>skip(5),KeyM:()=>$('mute').click(),KeyF:()=>$('full').click(),KeyV:()=>$('mic').click(),KeyC:()=>$('captions').click(),KeyT:()=>$('theater').click()};
  if (e.code==='Escape' && stage.classList.contains('enlarged')) $('full').click();
  if (e.code==='Space' && e.target.matches('button') && !stage.contains(e.target)) return;
  if (actions[e.code] && !e.repeat) {e.preventDefault();showControls();actions[e.code]();}
});
