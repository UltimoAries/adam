'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const log = [], cards = [];
  const runs = new Map();
  let units = [], active = null, context, reference, builtIn, loadingSample = false;
  const phone = () => document.body.dataset.mode === 'phone';
  const needsFile = () => phone() && $('voice').value === 'file';
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const db = (n, unit='dBFS') => Number.isFinite(n) ? n.toFixed(1)+' '+unit : '—';
  const modeName = mode => mode === 'wake' ? 'Wake' : 'Pickup';
  const source = () => reference ? 'Sample · '+reference.name : 'Live voice';
  const position = () => $('position').value.trim() || 'Default position';
  const phrase = row => row.text || (row.stt === 'no_speech' ? 'No speech transcribed' : '');
  const state = row => ({
    waiting: 'Waiting', receiving: 'Receiving audio…', processing: 'Transcribing…',
    wake: 'Woke', miss: 'No wake upload', pickup: 'Recorded', invalid: 'Excluded'
  })[row.status];
  function outcome(row) {
    const match = row.matched == null ? (row.stt ? 'Transcription unavailable' : '') :
      row.matched ? 'Request matched' : 'Request missed';
    return [state(row), row.reason, match, row.clipped ? 'Clipping' : '', phrase(row)].filter(Boolean).join(' · ');
  }
  function median(values) {
    const sorted = values.filter(Number.isFinite).sort((a,b) => a-b);
    const mid = Math.floor(sorted.length/2);
    return sorted.length % 2 ? sorted[mid] : (sorted[mid-1]+sorted[mid])/2;
  }
  function node(tag, text) {
    const el = document.createElement(tag);
    el.textContent = text;
    return el;
  }
  function stat(label, value) {
    const el = document.createElement('div');
    el.append(node('small',label), node('strong',value));
    return el;
  }
  function warning(message='') {
    $('warning').hidden = !message;
    $('warning').textContent = message;
  }
  async function api(path='', options={}) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 5000);
    try {
      const r = await fetch('/api/acoustics'+path, {...options, signal:controller.signal});
      if (r.status === 401) { location.assign('/'); throw new Error('Sign in first.'); }
      const result = await r.json();
      if (!r.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Speaker test unavailable.');
      return result;
    } finally { clearTimeout(timer); }
  }
  const selected = () => phone() ? cards : cards.filter(c => ['both', c.mount].includes($('target').value));
  function enabled() {
    const ids = selected().map(c => c.select.value);
    $('start').disabled = !!active || loadingSample || !ids.length || ids.some(id => !id) ||
      new Set(ids).size !== ids.length || (needsFile() && !reference);
    $('undo').disabled = !!active || !log.length;
    $('export').disabled = !log.length;
    for (const field of document.querySelectorAll('select,input,#remove,.switch button')) field.disabled = !!active || loadingSample;
    $('cancel').hidden = !active;
    $('start').hidden = !!active;
    $('start').textContent = phone() ? 'Start phone test' : 'Start trial';
    $('cancel').textContent = phone() ? 'Stop test' : 'Cancel trial';
  }
  function render(snapshot) {
    const mode = $('mode').value;
    $('duration').textContent = '3 pickup + '+(3*Number($('repeats').value))+' wake trials';
    $('fileBox').hidden = phone() && !needsFile();
    $('instructions').textContent = phone()
      ? 'Your phone plays the phrase automatically. Keep quiet as the test cycles through full level, −6 dB and −12 dB.'
      : reference ? 'Wait for your recording to play on cue.' : mode === 'wake'
      ? 'Stay quiet until the signal. Say the phrase once at a normal volume. Wait for results even if a speaker stays silent.'
      : 'Wait through the chime for the signal. Listen records for eight seconds with wake detection paused.';
    for (const {card, mount, select} of cards) {
      const unit = units.find(u => u.id === select.value);
      const rows = log.filter(t => t.mode === mode && t.position === position() && t.source === source())
        .flatMap(t => t.rows).filter(r => r.unit === select.value && r.mount === mount);
      const valid = rows.filter(r => r.status !== 'invalid');
      const matched = valid.filter(r => r.matched).length;
      const attempts = valid.filter(r => r.status === 'miss' || r.matched != null).length;
      const current = snapshot ? snapshot.rows.find(r => r.unit === select.value) : rows.at(-1);
      const info = card.querySelector('.state');
      info.textContent = unit ? (unit.online ? 'Online' : 'Offline') : '';
      info.classList.toggle('online', !!unit?.online);
      card.querySelector('.hardware').textContent = unit ? [unit.firmware, unit.wake_model].join(' · ') : 'Select a speaker';
      card.querySelector('.score').replaceChildren(
        mode === 'wake' ? stat('Wakes', valid.filter(r => r.status === 'wake').length+' / '+valid.length)
                        : stat('Recordings', valid.length),
        stat('Requests', matched+' / '+attempts),
        stat('Median dBFS', db(median(valid.map(r => r.level)), '').trim()));
      card.querySelector('.reading').replaceChildren(
        stat(mode === 'wake' ? 'Last wake' : 'Last phrase', db(current?.level)),
        stat('Room', db(current?.noise)), stat('Margin', db(current?.margin,'dB')));
      card.querySelector('.outcome').textContent = current ? outcome(current) : snapshot ? 'Sitting out' : 'No trials at this position';
    }
    enabled();
  }
  function stage(phase, title) {
    $('phase').textContent = title;
    $('phase').closest('.stage').dataset.phase = phase;
  }
  function reset() {
    stage('ready', phone() ? 'Automatic playback' : reference ? 'Ready to play sample' : 'Ready');
    warning();
    if (selected().length === 2 && cards[0].select.value && cards[0].select.value === cards[1].select.value)
      warning('Choose a different speaker for each mount.');
    render();
  }
  function history(list=$('history'), trials=log) {
    list.replaceChildren();
    for (const [i,trial] of trials.entries()) {
      const line = node('div','');
      line.className = 'log-row';
      const title = node('div','');
      title.append(node('strong','#'+(trial.step || i+1)+' · '+modeName(trial.mode)),
        node('p',trial.run ? PhoneTest.label(trial.gain_db) : trial.position+' · '+trial.source));
      line.append(title);
      for (const {mount} of cards) {
        const cell = node('div','');
        const row = trial.rows.find(r => r.mount === mount);
        if (row) {
          cell.append(node('strong',mount+' · '+row.name),node('p',outcome(row)));
          if (row.level != null) cell.append(node('small',db(row.level)+' · Margin '+db(row.margin,'dB')));
        } else cell.append(node('p','—'));
        line.append(cell);
      }
      list.prepend(line);
    }
  }
  function csv(trials) {
    const columns = ['trial','date','position','source','mode','mount','name','firmware','model',
      'run','left_mount','playback_gain_dB','session','stt',
      'status','matched','level_dBFS','room_dBFS','margin_dB','peak_dBFS','clipped','transcript','reason'];
    const rows = trials.flatMap((t,i) => t.rows.map(r => [t.step || i+1,t.run ? new Date(t.date*1000).toISOString() : t.date,
      t.position,t.sample || t.source,t.mode,r.mount,r.name,r.firmware,r.model,t.run,t.left,t.gain_db,t.id,r.stt,
      r.status,r.matched,r.level,r.noise,r.margin,r.peak,r.clipped,r.text,r.reason]));
    function quote(value) {
      const safe = typeof value === 'string' && /^\s*[=+@-]/.test(value) ? "'"+value : String(value ?? '');
      return '"'+safe.replaceAll('"','""')+'"';
    }
    const url = URL.createObjectURL(new Blob([[columns,...rows].map(r => r.map(quote).join(',')).join('\r\n')],{type:'text/csv'}));
    const link = document.createElement('a');
    link.href = url;
    link.download = 'adam-speakers-'+new Date().toISOString().slice(0,10)+'.csv';
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  }
  function showReport() {
    const trials = runs.get($('saved').value);
    $('report').hidden = $('steps').hidden = $('saveCsv').disabled = !trials?.length;
    if (!trials?.length) return;
    const {rows,verdict,insight,counts} = PhoneTest.summary(trials,median);
    const total = PhoneTest.plan(trials[0].repeats).length;
    $('verdict').textContent = (trials.length < total ? 'Partial run · ' : '') + verdict;
    $('insight').textContent = insight;
    $('counts').textContent = counts;
    $('numbers').replaceChildren();
    for (const [name,values,style] of rows) {
      const row = node('tr','');
      row.className = style;
      row.append(node('td',name), ...values.map(value => node('td',value)));
      $('numbers').append(row);
    }
    const [v4,v5] = trials[0].rows;
    $('counts').textContent += ' · V4 '+v4.name+' · V5 '+v5.name;
    history($('phoneHistory'),trials);
  }
  function addResults(results) {
    for (const t of results) {
      if (!runs.has(t.run)) runs.set(t.run,[]);
      runs.get(t.run).push(t);
    }
    while (runs.size > 20) runs.delete(runs.keys().next().value);
    const menu = $('saved');
    menu.replaceChildren();
    for (const [id,trials] of [...runs.entries()].reverse()) {
      const t = trials[0];
      const date = new Date(t.date*1000).toLocaleString([], {month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
      menu.add(new Option([date,t.position,t.left+' left',t.sample,trials.length+' steps'].join(' · '),id));
    }
    menu.hidden = !runs.size;
    showReport();
  }
  function check(run) {
    if (run.stopped || document.hidden) throw new Error(run.stopped || 'Page hidden. Test stopped.');
    if (run.buffer && context.state !== 'running') throw new Error('Playback interrupted. Test stopped.');
  }
  function stop(reason) {
    if (!active) return;
    active.stopped = reason;
    active.playback?.stop();
    stage('ready','Stopping…');
  }
  function play(run, gainDb) {
    const player = context.createBufferSource();
    const gain = context.createGain();
    gain.gain.value = 10**(gainDb/20);
    player.buffer = run.buffer;
    player.connect(gain).connect(context.destination);
    run.playback = player;
    run.ended = false;
    player.onended = () => {
      if (run.playback === player) run.ended = true;
      player.disconnect();
      gain.disconnect();
    };
    player.start();
  }
  async function trial(run, mode, series) {
    check(run);
    run.prompted = false;
    run.playback = null;
    const ids = run.pair.map(c => c.select.value);
    const request = {method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({mode,units:ids,series})};
    const trialStart = performance.now();
    let snapshot = await api('',request);
    run.id = snapshot.id;
    while (true) {
      check(run);
      if (performance.now()-trialStart > 46000) throw new Error('The trial timed out.');
      if (!series) render(snapshot);
      if (snapshot.phase === 'done') {
        if (!run.prompted) throw new Error(snapshot.rows.find(r => r.reason)?.reason || 'No signal. Try again.');
        if (run.buffer && !run.ended) throw new Error('Playback did not finish. This step was excluded.');
        if (series) {
          const saved = await api('/'+run.id+'/save',{method:'POST'});
          addResults([saved]);
        } else {
          const rows = snapshot.rows.map(row => ({...row,mount:run.pair.find(c => c.select.value === row.unit).mount}));
          log.push({date:run.date,id:run.id,position:run.position,source:source(),mode,rows});
          history();
        }
        run.id = null;
        return;
      }
      const seconds = Math.ceil(snapshot.seconds);
      if (snapshot.phase === 'connecting') stage('connecting','Waiting for recordings…');
      if (snapshot.phase === 'quiet') stage('quiet','Stay quiet · '+seconds);
      if (snapshot.phase === 'speak') {
        if (!run.prompted) {
          if (snapshot.seconds < 3.4) throw new Error('Prompt delayed. Retry with the page visible.');
          if (run.buffer) play(run,snapshot.gain_db || 0);
          run.prompted = true;
        }
        stage('speak',(run.buffer ? 'Playing sample' : 'Speak now')+' · '+seconds);
      }
      if (snapshot.phase === 'processing') stage('processing','Checking results…');
      await wait(snapshot.phase === 'processing' ? 450 : 160);
      check(run);
      snapshot = await api('/'+run.id);
    }
  }
  async function series(run) {
    const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2,'0')).join('');
    const repeats = Number($('repeats').value);
    const plan = PhoneTest.plan(repeats);
    const info = {run:id,repeats,left:$('left').value,position:run.position,sample:needsFile() ? 'phone file' : 'built-in'};
    $('running').hidden = false;
    $('progress').max = plan.length;
    $('progress').value = 0;
    for (const part of plan) {
      check(run);
      $('step').textContent = [part.step+' of '+plan.length,modeName(part.mode),PhoneTest.label(part.gain)].join(' · ');
      if (part.step > 1) {
        stage('ready','Letting speakers reset…');
        await wait(2200);
        check(run);
      }
      stage('starting','Checking speakers…');
      await trial(run,part.mode,{...info,step:part.step});
      $('progress').value = part.step;
    }
    stage('done','Test saved · '+plan.length+' trials');
    $('savedTitle').scrollIntoView({block:'start'});
  }
  async function start() {
    if (active || $('start').disabled) return;
    const run = {date:new Date().toISOString(),position:position(),pair:selected(),auto:phone()};
    active = run;
    warning();
    enabled();
    stage('starting','Checking speakers…');
    if (matchMedia('(max-width:740px)').matches) $('phase').closest('.stage').scrollIntoView({block:'center'});
    let lock;
    try {
      if (run.auto || reference) {
        // User gesture must unlock the audio device before any network request.
        context ??= new AudioContext();
        await context.resume();
        if (context.state !== 'running') throw new Error('Enable audio playback and try again.');
        if (run.auto && !needsFile()) {
          builtIn ??= await PhoneTest.load(context);
          run.buffer = builtIn;
        } else run.buffer = reference.buffer;
        if (run.auto && navigator.wakeLock) {
          try { lock = await navigator.wakeLock.request('screen'); } catch { /* Keep-awake is optional. */ }
        }
      }
      if (run.auto) await series(run);
      else {
        await trial(run,$('mode').value);
        stage('done','Trial '+log.length+' complete');
        if (matchMedia('(max-width:740px)').matches) $('pair').scrollIntoView({block:'start'});
      }
    } catch (e) {
      run.playback?.stop();
      stage('ready',run.auto ? 'Test stopped' : 'Trial not scored');
      warning(e.message+(run.id ? ' Current recordings will finish automatically.' : ''));
      // Preserve the short action suppression window for any wake already in flight.
      if (run.id && !run.prompted) {
        try { await api('/'+run.id,{method:'DELETE'}); } catch { /* Server window expires on its own. */ }
      }
    } finally {
      lock?.release().catch(() => {});
      active = null;
      $('running').hidden = true;
      render();
    }
  }
  $('start').onclick = start;
  $('cancel').onclick = () => stop('Stopped by user.');
  document.addEventListener('visibilitychange',() => { if (document.hidden) stop('Screen hidden. Completed steps are saved.'); });
  window.addEventListener('pagehide',() => stop('Page closed.'));
  for (const [id,mode] of [['automatic','phone'],['manual','single']]) {
    $(id).onclick = () => {
      document.body.dataset.mode = mode;
      $('automatic').setAttribute('aria-pressed',String(phone()));
      $('manual').setAttribute('aria-pressed',String(!phone()));
      reset();
    };
  }
  $('saved').onchange = showReport;
  $('saveCsv').onclick = () => csv(runs.get($('saved').value));
  $('export').onclick = () => csv(log);
  $('undo').onclick = () => { log.pop(); history(); reset(); };
  $('remove').onclick = () => { reference = null; $('sample').value = ''; reset(); };
  $('sample').onchange = async () => {
    const file = $('sample').files[0];
    if (!file) return;
    loadingSample = true;
    enabled();
    try {
      if (file.size > 4*1024*1024) throw new Error('Choose a sample under 4 MiB.');
      context ??= new AudioContext();
      const buffer = await context.decodeAudioData(await file.arrayBuffer());
      if (buffer.duration > 4 || buffer.duration < .5) throw new Error('Choose a recording between 0.5 and 4 seconds.');
      reference = {name:file.name,buffer};
      reset();
    } catch (e) {
      reference = null;
      $('sample').value = '';
      reset();
      warning(e.message);
    } finally { loadingSample = false; enabled(); }
  };
  for (const id of ['mode','target','position','repeats','voice','left']) $(id).oninput = reset;
  async function init() {
    try {
      units = await api();
      for (const mount of ['V4','V5']) {
        const card = $('speaker').content.firstElementChild.cloneNode(true);
        card.querySelector('.mount').textContent = mount;
        const select = card.querySelector('select');
        select.setAttribute('aria-label',mount+' speaker');
        select.add(new Option('Choose speaker',''));
        for (const u of units) select.add(new Option(u.name,u.id));
        select.value = units.find(u => u.mount === mount)?.id || '';
        select.onchange = reset;
        $('pair').append(card);
        cards.push({card,mount,select});
      }
      addResults(await api('/results'));
      reset();
      setInterval(async () => {
        if (active) return;
        try {
          units = await api();
          if (!active) render();
        } catch { /* The next trial always rechecks readiness. */ }
      }, 10000);
    } catch (e) { warning(e.message); }
  }
  init();
})();
