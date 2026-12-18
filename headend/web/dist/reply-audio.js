'use strict';
// Only render an existing answer. Playback must never submit a command or page.
(() => {
  const toggle = document.getElementById('browserSpeak');
  const key = 'adam.browserSpeak';
  let context, active, turn = 0, localOnly = false;
  try { toggle.checked = sessionStorage.getItem(key) === '1'; } catch {}

  function unlock() {
    if (localOnly) return;
    try {
      context ??= new (window.AudioContext || window.webkitAudioContext)();
      // Called during the click, before awaiting the command or fetching speech.
      if (context.state !== 'running') context.resume().catch(() => {});
    } catch {} // The answer stays readable even on devices without Web Audio.
  }
  function stop() {
    const old = active;
    active = null;
    if (!old) return;
    old.controller.abort();
    if (old.source) old.source.stop();
    if (old.utterance) window.speechSynthesis.cancel();
    old.button.textContent = 'Play reply';
  }
  function clear() {
    turn++;
    stop();
    toggle.checked = false;
    try { sessionStorage.removeItem(key); } catch {}
    if (context) context.close().catch(() => {});
    context = null;
  }
  toggle.onchange = () => {
    if (!toggle.checked) return clear();
    try { sessionStorage.setItem(key, '1'); } catch {}
    unlock();
  };
  window.addEventListener('pagehide', () => { turn++; stop(); });

  async function synthesize(text, voice, signal) {
    async function settings(path) {
      const response = await fetch(path, {signal});
      if (!response.ok) throw Error();
      return response.json();
    }
    const voice_id = voice || (await settings('/api/queries/settings')).voice_id ||
      (await settings('/api/voices')).default_voice;
    // Status summaries can exceed the 200-character Piper input limit.
    // Keep requests sequential because the Pi has one synthesis worker.
    const clips = [];
    while (text) {
      let end = text.length;
      if (end > 200) {
        const sentence = Math.max(text.lastIndexOf('. ', 199), text.lastIndexOf('? ', 199));
        end = sentence >= 60 ? sentence + 1 : text.lastIndexOf(' ', 190);
        if (end <= 0) end = 190;
      }
      const response = await fetch('/api/voices/preview', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({text:text.slice(0,end), voice_id}), signal
      });
      if (!response.ok) throw Error();
      clips.push(await context.decodeAudioData(await response.arrayBuffer()));
      text = text.slice(end).trimStart();
    }
    if (clips.length === 1) return clips[0];
    const result = context.createBuffer(1, clips.reduce((n,c) => n+c.length, 0), context.sampleRate);
    let offset = 0;
    for (const clip of clips) {
      result.copyToChannel(clip.getChannelData(0), 0, offset);
      offset += clip.length;
    }
    return result;
  }

  function attach(target, reply, auto = false) {
    const text = reply?.text?.trim();
    if (!text || ['working','ignored','unknown'].includes(reply.status)) return;
    const box = document.createElement('span'), button = document.createElement('button');
    const note = document.createElement('span');
    box.className = 'reply-audio';
    button.type = 'button';
    button.textContent = 'Play reply';
    note.className = 'help';
    note.setAttribute('role', 'status');
    box.append(button, note);
    target.append(box);
    let buffer;
    async function play() {
      const playing = active?.button === button;
      stop();
      if (playing) return;
      unlock();
      const job = active = {button, controller:new AbortController()};
      const finish = message => {
        if (active !== job) return;
        active = null;
        button.textContent = 'Play reply';
        note.textContent = message;
      };
      note.textContent = '';
      button.textContent = 'Cancel audio';
      try {
        // Restricted family accounts cannot call administrator voice APIs.
        if (localOnly) {
          const speech = window.speechSynthesis;
          const voice = speech?.getVoices().find(v => v.localService && /^en\b/i.test(v.lang));
          if (!voice) return finish(' No local English voice available. Try Play reply again.');
          const utterance = job.utterance = new SpeechSynthesisUtterance(text);
          utterance.voice = voice;
          utterance.onend = () => finish('');
          utterance.onerror = () => finish(' Audio unavailable. Try Play reply again.');
          button.textContent = 'Stop reply';
          speech.speak(utterance);
          return;
        }
        if (!context) return finish(' This browser does not support audio playback.');
        buffer ??= await synthesize(text, reply.voice_id, job.controller.signal);
        if (active !== job) return;
        if (context.state !== 'running') return finish(' Tap Play reply to allow sound.');
        const source = job.source = context.createBufferSource();
        source.buffer = buffer;
        source.connect(context.destination);
        source.onended = () => finish('');
        source.start();
        button.textContent = 'Stop reply';
      } catch { finish(' Audio unavailable. Try Play reply again.'); }
    }
    button.onclick = () => { turn++; play(); };
    if (auto) play();
  }

  window.replyAudio = {
    attach, clear,
    useDeviceVoice() {
      localOnly = true;
      window.speechSynthesis?.getVoices();
    },
    begin() {
      stop();
      const current = ++turn;
      if (toggle.checked) unlock();
      return (target, reply) => attach(target, reply, toggle.checked && current === turn);
    }
  };
})();
