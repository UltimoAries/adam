'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const menus = [...document.querySelectorAll('.voice-menu')];
  menus.forEach(menu => menu.addEventListener('toggle', () => {
    if (menu.open) menus.forEach(other => { if (other !== menu) other.open = false; });
  }));
  document.addEventListener('click', event => {
    if (!event.target.closest('.voice-menu')) menus.forEach(menu => { menu.open = false; });
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') menus.forEach(menu => {
      if (menu.open) { menu.open = false; menu.querySelector('summary').focus(); }
    });
  });
  const id = () => crypto.randomUUID().replaceAll('-', '');
  let contextId = sessionStorage.getItem('adam-kiosk-context');
  // randomUUID is unavailable on insecure LAN HTTP. The setup message still works.
  if (!contextId && window.isSecureContext) { contextId = id(); sessionStorage.setItem('adam-kiosk-context', contextId); }
  let signedIn = false, capable = false, mode = 'ready', epoch = 0, context, workletLoaded = false;
  let stream, source, capture, watchdog, frames = [], total = 0, speech = 0, quiet = 0;
  let replyUrl, audioBuffer, playbackEnd = 0, playbackGeneration = 0, autoReply = false, loadingReplay = false;
  const playback = new Set();
  let wakeLock, wantAwake = false, polling = false, activeRequest;
  let wantWake = false, wakeListener, rearmTimer;
  const screen=new AdamKioskScreen(()=>signedIn && mode==='ready' && !playback.size && !loadingReplay && !activeRequest);
  const views=new AdamKioskViews(screen,api);
  function createContext() {
    const next=new AudioContext();workletLoaded=false;
    next.addEventListener('statechange',()=>{
      if(context===next && ['suspended','interrupted','closed'].includes(next.state)){
        stopReply();
        if (!wantWake) return;
        disableWake('Audio was interrupted. Enable Hey Adam again when ready.');
        if(['recording','finishing'].includes(mode))cancel('Recording cancelled because audio was interrupted.');
      }
    });
    return next;
  }
  function pauseWake() { clearTimeout(rearmTimer); wakeListener?.stop(); wakeListener=null; }
  function disableWake(message) {
    wantWake=false; pauseWake(); $('wake').textContent='Enable Hey Adam'; $('wake').setAttribute('aria-pressed','false');
    if(message && signedIn) {screen.wake();state(mode,message);}
  }
  function rearmWake() {
    clearTimeout(rearmTimer);
    if(!wantWake || !signedIn || mode!=='ready' || playback.size || loadingReplay || activeRequest || document.hidden || !navigator.onLine || wakeListener)return;
    rearmTimer=setTimeout(async()=>{
      if(!wantWake || !signedIn || mode!=='ready' || playback.size || loadingReplay || activeRequest || document.hidden)return;
      const listener=new AdamWake(wakeDetected,message=>disableWake(message)); wakeListener=listener;
      $('connection').textContent='Starting wake microphone…';
      await listener.start(context);
      if(wakeListener===listener && listener.active)state('ready','Listening for “Hey Adam”.');
    },1200); // Do not listen to the trailing speaker audio.
  }
  async function toggleWake() {
    if(wantWake){disableWake('Hey Adam is off. Tap to speak when ready.');return;}
    if(!signedIn || !capable || busy() || mode==='recording' || document.hidden)return;
    try {
      if(!context || context.state==='closed')context=createContext();
      await context.resume();
      if(!workletLoaded){await context.audioWorklet.addModule('/assets/kiosk-capture.js');workletLoaded=true;}
      if(!signedIn || document.hidden || busy())return;
      wantWake=true; $('wake').textContent='Hey Adam: on'; $('wake').setAttribute('aria-pressed','true');
      state('ready','Starting Hey Adam…');
    } catch {disableWake('Wake microphone could not start. Tap to speak is still available.');}
  }
  function handleCapture(current) {
    stream.getAudioTracks()[0].onended=()=>{disableWake();if(mode==='recording')cancel('Microphone disconnected. Tap to reconnect.');};
    capture.onprocessorerror=()=>{disableWake();cancel('Audio capture stopped. Tap to reconnect.');};
    capture.port.onmessage=event=>{
      if(current!==epoch)return;
      if(event.data.type==='done'){submit(current);return;}
      const pcm=event.data.pcm.slice(0,240000-total);frames.push(pcm);total+=pcm.length;
      const rms=pcm.length?Math.sqrt(pcm.reduce((sum,x)=>sum+(x/32768)**2,0)/pcm.length):0;
      $('level').value=Math.min(1,rms*12);
      if(rms>=.012){speech+=pcm.length;quiet=0;}else quiet+=pcm.length;
      if(mode==='recording'){
        if(total>=240000 || (speech>=1600 && total>=16000 && quiet>=14400))finish();
        else if(!speech && total>=96000)cancel('I did not hear speech. Try again.');
      }
    };
    watchdog=setTimeout(()=>{if(['recording','finishing'].includes(mode)){disableWake();cancel('Audio capture stopped responding. Tap to try again.');}},17000);
  }
  function wakeDetected(recording) {
    wakeListener=null;
    if(!wantWake || !signedIn || mode!=='ready' || document.hidden || playback.size || activeRequest){
      recording.capture.disconnect();recording.source.disconnect();recording.stream.getTracks().forEach(t=>t.stop());return;
    }
    const current=++epoch;stopReply();replyUrl=audioBuffer=null;$('play').hidden=true;
    ({stream,source,capture}=recording);frames=recording.frames;total=frames.reduce((n,f)=>n+f.length,0);speech=quiet=0;
    $('transcript').textContent=$('answer').textContent='—';
    handleCapture(current);state('recording','Hey Adam heard you. Speak your command…');
  }
  const busy = () => ['preparing','finishing','sending','processing'].includes(mode);
  function state(next, message) {
    if(next!=='ready' || mode!=='ready')screen.wake();
    mode = next; $('status').textContent = message;
    $('talk').disabled = !signedIn || !capable || busy() || !navigator.onLine;
    $('talk').textContent = next === 'recording' ? 'Finish speaking' : 'Tap to speak';
    $('talk').dataset.recording = String(next === 'recording');
    $('cancel').hidden = !['preparing','recording','finishing'].includes(next);
    $('speaker').disabled = busy() || next === 'recording';
    $('wake').disabled = !signedIn || !capable || (!wantWake && (busy() || next==='recording' || !navigator.onLine));
    $('connection').textContent = next === 'recording' ? 'Microphone on' : wakeListener?.stream ? 'Microphone on · Hey Adam' : 'Microphone off';
    if(next==='ready')rearmWake();
  }
  function stopMic() {
    clearTimeout(watchdog); capture?.disconnect(); source?.disconnect();
    stream?.getTracks().forEach(t => t.stop()); capture = source = stream = null; $('level').value = 0;
  }
  function stopReply() {
    autoReply = loadingReplay = false; playbackGeneration++; playbackEnd = 0;
    for (const node of playback) {
      node.onended = null;
      try { node.stop(); } catch {}
      node.disconnect();
    }
    playback.clear();
  }
  function queueAudio(buffer) {
    const node = context.createBufferSource();
    node.buffer = buffer; node.connect(context.destination);
    const start = Math.max(context.currentTime, playbackEnd);
    node.onended = () => {
      playback.delete(node); node.disconnect();
      if (!playback.size) { screen.activity(); rearmWake(); }
    };
    node.start(start); playback.add(node); playbackEnd = start + buffer.duration;
  }
  async function loadAudio(url) {
    const raw = await (await api(url)).arrayBuffer();
    return context.decodeAudioData(raw);
  }
  function cancel(message = 'Recording cancelled. Tap to speak when ready.') {
    epoch++; stopMic(); frames = []; state('ready', message);
  }
  function signedOut(message) {
    views.stop();
    screen.stop();
    disableWake();
    signedIn = false; epoch++; stopMic(); stopReply(); frames = []; replyUrl = audioBuffer = null;
    context?.close().catch(()=>{}); context = null; workletLoaded = false;
    wakeLock?.release().catch(()=>{}); wantAwake = false;
    sessionStorage.removeItem('adam-kiosk-pending'); activeRequest = null;
    $('transcript').textContent = $('answer').textContent = '—'; $('play').hidden = true;
    $('map').removeAttribute('src'); $('map').hidden = true;
    $('station').hidden = true; $('access').hidden = false; $('signOut').hidden = true;
    $('accessMessage').textContent = message;
  }
  async function api(path, options = {}) {
    const response = await fetch(path, {cache:'no-store', ...options, signal:options.signal || AbortSignal.timeout(20000)});
    if (!response.ok) {
      let detail; try { detail = (await response.json()).detail; } catch {}
      if ([401,403].includes(response.status)) signedOut(detail || 'Sign in again to use voice.');
      throw Error(typeof detail === 'string' ? detail : `Request failed (${response.status}).`);
    }
    return response;
  }
  function wav() {
    const buffer = new ArrayBuffer(44 + total * 2), view = new DataView(buffer);
    const text = (offset, value) => [...value].forEach((c,i) => view.setUint8(offset+i,c.charCodeAt(0)));
    text(0,'RIFF'); view.setUint32(4,36+total*2,true); text(8,'WAVE'); text(12,'fmt ');
    view.setUint32(16,16,true); view.setUint16(20,1,true); view.setUint16(22,1,true);
    view.setUint32(24,16000,true); view.setUint32(28,32000,true); view.setUint16(32,2,true); view.setUint16(34,16,true);
    text(36,'data'); view.setUint32(40,total*2,true); let offset=44;
    for (const frame of frames) for (const sample of frame) { view.setInt16(offset,sample,true); offset+=2; }
    return buffer;
  }
  async function start() {
    if (!signedIn || !capable || busy()) return;
    if (mode === 'recording') { finish(); return; }
    pauseWake();
    stopReply(); replyUrl = audioBuffer = null; $('play').hidden = true;
    const current = ++epoch; frames = []; total = speech = quiet = 0;
    $('transcript').textContent = $('answer').textContent = '—'; state('preparing','Allow microphone access to speak to ADAM.');
    try {
      if (!context || context.state === 'closed') context = createContext();
      await context.resume(); // Called from the tap so Safari permits later playback.
      if (!workletLoaded) { await context.audioWorklet.addModule('/assets/kiosk-capture.js'); workletLoaded = true; }
      if (current !== epoch || document.hidden) return;
      const incoming = await navigator.mediaDevices.getUserMedia({video:false,audio:{channelCount:1,echoCancellation:true,noiseSuppression:true,autoGainControl:true}});
      if (current !== epoch || document.hidden) { incoming.getTracks().forEach(t=>t.stop()); return; }
      stream = incoming; source = context.createMediaStreamSource(stream);
      capture = new AudioWorkletNode(context,'adam-capture'); source.connect(capture); capture.connect(context.destination);
      handleCapture(current);
      state('recording','Listening… Pause when finished, or tap Finish speaking.');
    } catch (error) {
      if (current === epoch) { disableWake(); cancel(error.name === 'NotAllowedError' ? 'Microphone permission was denied. Allow it in Safari’s website settings, then tap again.' : 'Microphone could not start. Check permission and keep this page open.'); }
    }
  }
  function finish() { if (mode !== 'recording') return; state('finishing','Finishing recording…'); capture?.port.postMessage('finish'); }
  async function submit(current) {
    if (current !== epoch || !['recording','finishing'].includes(mode)) return;
    stopMic();
    if (total < 1600 || speech < 1600) { cancel('I did not hear enough speech. Tap to try again.'); return; }
    const body = wav(); frames = []; const requestId = id(); activeRequest = requestId;
    autoReply = !document.hidden && context.state === 'running';
    sessionStorage.setItem('adam-kiosk-pending',requestId);
    state('sending','Sending your command…');
    try {
      const headers = {'Content-Type':'audio/wav','X-Context-ID':contextId,'X-Kiosk-Early-Audio':'1'};
      if ($('speaker').value) headers['X-Speaker-ID'] = $('speaker').value;
      await api(`/api/kiosk/commands/${requestId}`,{method:'POST',headers,body});
    } catch (error) {
      if (!signedIn) return;
      // Never automatically POST again: the server may have accepted the command.
      state('processing','Checking whether ADAM received your command…');
    }
    if (signedIn) poll(requestId);
  }
  async function poll(requestId) {
    if (polling) return; polling = true; const deadline = Date.now()+150000;
    const path = `/api/kiosk/commands/${requestId}/audio`, replyEpoch = epoch;
    const canPlay = () => autoReply && signedIn && activeRequest === requestId && epoch === replyEpoch &&
      !document.hidden && context?.state === 'running';
    let nextPart = 0;
    try {
      while (signedIn && activeRequest === requestId && Date.now() < deadline) {
        const response = await fetch(`/api/kiosk/commands/${requestId}`,{cache:'no-store',signal:AbortSignal.timeout(15000)});
        if (response.status === 404) throw Error('ADAM did not save this command. Check the device state before trying again.');
        if ([401,403].includes(response.status)) { signedOut('Your session ended. Sign in again.'); return; }
        if (!response.ok) throw Error('The result is unavailable. Check the device or timer before trying again.');
        const result = await response.json();
        if (!signedIn || activeRequest !== requestId || epoch !== replyEpoch) return;
        $('transcript').textContent = result.text || '—';
        if (result.reply?.delivery_error) autoReply = false;
        while (nextPart < result.part_count && canPlay()) {
          try {
            const buffer = await loadAudio(path+'?part='+nextPart);
            if (!canPlay()) break;
            queueAudio(buffer); nextPart++;
          } catch { autoReply = false; }
        }
        if (!signedIn || epoch !== replyEpoch) return;
        if (['transcribing','working','speaking'].includes(result.status)) {
          const pendingMessage = {transcribing:'Recognizing your speech…', speaking:'Preparing the spoken reply…', working:'ADAM is working…'};
          state('processing',nextPart ? 'ADAM is speaking…' : pendingMessage[result.status]);
          await new Promise(resolve=>setTimeout(resolve,result.status==='transcribing'?500:200)); continue;
        }
        if(result.status!=='done')disableWake();
        $('answer').textContent = result.reply?.text || result.reply?.error || 'No reply was returned.';
        if (result.audio_ready) {
          replyUrl = path;
          if (!nextPart && canPlay()) {
            try {
              const decoded = await loadAudio(path);
              if (!signedIn || replyEpoch !== epoch) return;
              audioBuffer = decoded;
              if (canPlay()) queueAudio(audioBuffer);
            } catch { autoReply = false; }
          }
          if (!signedIn || replyEpoch !== epoch) return;
          $('play').hidden = false;
        }
        sessionStorage.removeItem('adam-kiosk-pending'); activeRequest = null;
        let message = result.status === 'done' ? 'Ready for your next command.' : 'Check the result before trying again.';
        if (replyUrl && !autoReply) message = 'Tap Play reply to hear the answer.';
        state('ready',result.reply?.delivery_error || message);
        return;
      }
      if (signedIn) throw Error('The reply is taking too long. Check the device or timer before trying again.');
    } catch (error) {
      if (signedIn && epoch === replyEpoch) { stopReply(); disableWake(); sessionStorage.removeItem('adam-kiosk-pending'); activeRequest = null; state('ready',error.name==='TimeoutError' || error instanceof TypeError ? 'Connection lost. Check the device or timer before sending another command.' : error.message); }
    } finally { polling = false; }
  }
  async function playReply() {
    if (!replyUrl || !signedIn || mode !== 'ready') return;
    screen.wake(); pauseWake(); stopReply();
    const generation = playbackGeneration;
    loadingReplay = true;
    try {
      if (!context || context.state === 'closed') context = createContext();
      await context.resume();
      const buffer = audioBuffer || await loadAudio(replyUrl);
      if (generation !== playbackGeneration || !signedIn || document.hidden) return;
      audioBuffer = buffer; queueAudio(buffer);
    } catch {
      if (generation === playbackGeneration) $('status').textContent='Audio could not play. Tap Play reply again.';
    } finally {
      if (generation === playbackGeneration) { loadingReplay = false; rearmWake(); }
    }
  }
  async function keepAwake() {
    if (!wantAwake || document.hidden || !signedIn) return;
    try { wakeLock = await navigator.wakeLock.request('screen'); $('awakeStatus').textContent = 'Screen wake lock active. Guided Access is recommended on iPad.';
      wakeLock.addEventListener('release',()=>{wakeLock=null;$('awakeStatus').textContent='Screen wake lock released. Keep ADAM in the foreground.';});
    } catch { $('awakeStatus').textContent = 'Use iPad Guided Access with Display Auto-Lock set to Never.'; }
  }
  async function init() {
    try {
      const auth = await (await api('/api/auth/status')).json();
      if (!auth.authenticated) { signedOut('Sign in with an administrator account to test voice on this iPad.'); return; }
      if (auth.user?.role !== 'admin' || auth.user?.wall_display || auth.user?.must_change_password) { signedOut('Voice testing needs a regular administrator session. Sign out of map-only wall mode first.'); return; }
      const config = await (await api('/api/kiosk')).json(); signedIn = true;
      screen.start();
      $('access').hidden=true; $('station').hidden=false; $('signOut').hidden=false;
      for (const unit of config.speakers) $('speaker').add(new Option(unit.name+(unit.online?'':' (offline)'),unit.id));
      $('map').src='/map?kiosk=1'; $('map').hidden=false;
      views.start();
      capable=window.isSecureContext && !!navigator.mediaDevices?.getUserMedia && !!window.AudioWorkletNode;
      if (!capable) { $('requirements').hidden=false; $('requirements').textContent='Microphone access needs a trusted HTTPS address and a browser with AudioWorklet support. Open the HTTPS kiosk address in Safari after trusting the ADAM certificate.'; }
      if (config.certificate_available) { $('httpsSetup').hidden=false; $('httpsLink').href=config.https_url; }
      state('ready',capable?'Tap below, then speak.':'The map is available. Voice needs HTTPS setup.');
      activeRequest=sessionStorage.getItem('adam-kiosk-pending'); if(activeRequest) { state('processing','Checking your last command…'); poll(activeRequest); }
    } catch { $('accessMessage').textContent='ADAM is unavailable. Check the connection and reload.'; }
  }
  $('talk').onclick=start; $('cancel').onclick=()=>cancel(); $('wake').onclick=toggleWake;
  $('play').onclick=playReply;
  $('keepAwake').onclick=()=>{wantAwake=true;keepAwake();};
  $('signOut').onclick=async()=>{disableWake();epoch++;stopMic();stopReply();try{await api('/api/auth/logout',{method:'POST'});}finally{signedOut('Signed out of voice kiosk.');}};
  document.addEventListener('visibilitychange',()=>{
    if (document.hidden) { disableWake('Hey Adam paused in the background. Enable it again when ready.'); if (['recording','preparing','finishing'].includes(mode)) cancel('Recording cancelled while ADAM was in the background.'); stopReply(); }
    else { keepAwake(); if (signedIn) checkSession(); }
  });
  window.addEventListener('pagehide',()=>{screen.stop();disableWake();epoch++;stopMic();stopReply();context?.close().catch(()=>{});});
  window.addEventListener('offline',()=>{stopReply();disableWake();if (['recording','preparing','finishing'].includes(mode)) cancel('Connection lost. Recording cancelled.');else state(mode,'Connection lost. Check the result before trying again.');});
  window.addEventListener('online',()=>{if(signedIn&&!busy())state('ready','Connection restored. Tap to speak.');});
  async function checkSession() { try { const auth=await(await api('/api/auth/status')).json(); if(!auth.authenticated || auth.user?.role!=='admin' || auth.user?.wall_display || auth.user?.must_change_password)signedOut('Your session ended. Sign in again.'); } catch { if(wantWake)disableWake('Connection lost. Enable Hey Adam after reconnecting.'); } }
  document.addEventListener('adam-kiosk-camera-auth',()=>signedOut('Your camera session ended. Sign in again.'));
  setInterval(()=>{if(signedIn&&!document.hidden)checkSession();},30000);
  init();
})();
