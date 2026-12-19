// WebSocket audio relay: the same private origin transports the movie and voice.
let audio, gain, analyser, captureReady, capture, input, stream;
let requesting = false, generation = 0, deaf = false;
const nextStart = new Map(), speakingTimers = new Map();
const meterBuffer = new Float32Array(4096);
function outputLevel() {
  if (gain) gain.gain.value = deaf ? 0 : +$('voiceVolume').value/100;
  $('level').textContent = `${$('voiceVolume').value}%`;
  paint($('voiceVolume'));
}
function resumeVoices() {
  if (!window.AudioContext) return;
  if (!audio) {
    audio = new AudioContext({latencyHint:'interactive'});
    gain = audio.createGain();
    analyser = audio.createAnalyser();
    analyser.fftSize = meterBuffer.length;
    gain.connect(analyser).connect(audio.destination);
    outputLevel();
    setInterval(()=>{
      analyser.getFloatTimeDomainData(meterBuffer);
      let peak=0;
      for (const n of meterBuffer) peak=Math.max(peak,Math.abs(n));
      $('voiceMeter').value=peak;
    },65);
  }
  if (audio.state !== 'running') audio.resume().then(()=>{$('unlock').hidden=true;}).catch(()=>{});
  else $('unlock').hidden=true;
}
for (const event of ['pointerup','keydown']) {
  document.addEventListener(event,()=>{ if (audio?.state!=='running') resumeVoices(); },{capture:true});
}
$('unlock').onclick=resumeVoices;
function speaking(id,frame) {
  const avatar=$('avatar-'+id);
  if (!avatar || !frame.some(x=>Math.abs(x)>950)) return;
  avatar.classList.add('talking');
  clearTimeout(speakingTimers.get(id));
  speakingTimers.set(id,setTimeout(()=>avatar.classList.remove('talking'),270));
}
function receiveVoice(data) {
  if (data.byteLength!==641 || deaf || !online()) return;
  if (!audio || audio.state!=='running') { $('unlock').hidden=false;return; }
  const id = new Uint8Array(data)[0];
  const samples = new Int16Array(data.slice(1));
  speaking(id,samples);
  if (!gain.gain.value) return;
  const now=audio.currentTime;
  // Each speaker gets an independent jitter buffer; never build a backlog.
  let at=nextStart.get(id)||0;
  if (at<now+.004) at=now+.063;
  if (at>now+.20) return;
  const chunk=audio.createBuffer(1,320,16000);
  const channel=chunk.getChannelData(0);
  for (let i=0;i<320;i++) channel[i]=samples[i]/32768;
  const src=audio.createBufferSource();
  src.buffer=chunk;src.connect(gain);src.start(at);
  nextStart.set(id,at+chunk.duration);
}
function micUI() {
  const active=!!capture;
  $('mic').setAttribute('aria-pressed',String(active));
  glyph($('mic').querySelector('i'),active?'mic':'micOff');
  $('mic').querySelector('span').textContent=requesting?'Отменить запрос':active?'Выключить микрофон':'Включить микрофон';
}
function stopMic() {
  generation++;
  if (capture) {
    capture.port.onmessage=null;capture.port.close();capture.disconnect();
    if (online()) send({type:'mic',on:false});
  }
  input?.disconnect();
  stream?.getTracks().forEach(track=>track.stop());
  input=capture=stream=null;requesting=false;micUI();
}
async function startMic() {
  if (!online()) return;
  if (!isSecureContext || !navigator.mediaDevices?.getUserMedia) {
    return toast('Для микрофона откройте комнату через HTTPS или localhost.');
  }
  const id=++generation;
  requesting=true;micUI();
  try {
    resumeVoices();
    if (!audio?.audioWorklet) throw new Error('AudioWorklet');
    captureReady ||= audio.audioWorklet.addModule('/static/microphone.js').catch(e=>{captureReady=null;throw e;});
    await captureReady;
    if (id!==generation) return;
    const device = $('inputDevice').value;
    const micStream=await navigator.mediaDevices.getUserMedia({video:false,audio:{
      echoCancellation:true, noiseSuppression:true, autoGainControl:true, channelCount:1,
      ...(device?{deviceId:{exact:device}}:{})
    }});
    if (id!==generation || !online()) {micStream.getTracks().forEach(t=>t.stop());return;}
    stream=micStream;
    input=audio.createMediaStreamSource(stream);
    capture=new AudioWorkletNode(audio,'capture-16k',{channelCount:1,channelCountMode:'explicit'});
    capture.port.onmessage=({data})=>{
      if (id!==generation || !online() || ws.bufferedAmount>6400) return;
      speaking(me,new Int16Array(data));ws.send(data);
    };
    input.connect(capture).connect(audio.destination);
    stream.getAudioTracks()[0].onended=()=>{if (id===generation) stopMic();};
    requesting=false;micUI();send({type:'mic',on:true});
  } catch(e) {
    if (id!==generation) return;
    stopMic();
    const errors={NotAllowedError:'Разрешите доступ к микрофону в настройках сайта.',NotFoundError:'Микрофон не найден.',NotReadableError:'Микрофон занят другим приложением.',OverconstrainedError:'Выберите другой микрофон.'};
    toast(errors[e.name] || 'Микрофон недоступен. Попробуйте открыть сайт в обычном браузере.');
  }
}
$('mic').onclick=()=>requesting||capture?stopMic():startMic();
$('listen').onclick=()=>{
  deaf=!deaf;
  $('listen').setAttribute('aria-pressed',String(deaf));
  glyph($('listen'),deaf?'phonesOff':'phones',deaf?'Включить голоса':'Отключить голоса');
  $('unlock').hidden=true;
  outputLevel();
};
$('voiceVolume').oninput=outputLevel;
$('audioSettings').onclick=async()=>{
  show('sound','Голосовой чат');outputLevel();
  try {
    const inputs=(await navigator.mediaDevices.enumerateDevices()).filter(d=>d.kind==='audioinput' && d.deviceId && d.deviceId!=='default');
    const list=$('inputDevice'), previous=list.value;
    list.replaceChildren(new Option('Системный микрофон',''));
    inputs.forEach((d,i)=>list.add(new Option(d.label||`Микрофон ${i+1}`,d.deviceId)));
    if (inputs.some(d=>d.deviceId===previous)) list.value=previous;
  } catch { $('inputDevice').disabled=true; }
};
$('inputDevice').onchange=()=>{ if (capture) {stopMic();startMic();} };
window.addEventListener('pagehide',stopMic);
