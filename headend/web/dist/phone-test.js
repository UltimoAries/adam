'use strict';
// Both columns use exactly the same attempts. A missing upload with continued
// idle polling counts against both wake and command success on that side.
const PhoneTest = (() => {
  const gains = [0, -6, -12];
  const paired = (t, test) => t.rows.length === 2 && t.rows.every(test);
  const valid = t => paired(t, r => r.status !== 'invalid');
  const matched = t => paired(t, r => r.status === 'miss' || typeof r.matched === 'boolean');
  const rate = (trials, test) => [0,1].map(i => trials.filter(t => test(t.rows[i])).length);
  const label = db => db === 0 ? 'Full level' : '−'+Math.abs(db)+' dB';

  function summary(trials, median) {
    const rows = [];
    const usable = trials.filter(valid);
    const wake = usable.filter(t => t.mode === 'wake');
    const requests = wake.filter(matched);
    const clean = usable.filter(t => t.mode === 'pickup' &&
      paired(t, r => Number.isFinite(r.level) && Number.isFinite(r.margin) && !r.clipped));
    function scores(name, attempts, test, style) {
      const totals = rate(attempts, test);
      rows.push([name, totals.map(n => attempts.length ? n+' / '+attempts.length : '—'), style]);
      return totals;
    }
    const success = scores('Full requests', requests, r => r.matched, 'total');
    const hits = scores('Wake uploads', wake, r => r.status === 'wake', 'total');
    for (const gain of gains)
      scores(label(gain)+' wakes', wake.filter(t => t.gain_db === gain), r => r.status === 'wake', 'sub');
    for (const [field,name] of [['level','Pickup · dBFS'],['noise','Room · dBFS'],['margin','Margin · dB']])
      rows.push([name,[0,1].map(i => clean.length ? median(clean.map(t => t.rows[i][field])).toFixed(1) : '—'),'']);
    const difference = success[1] - success[0];
    const delta = median(clean.map(t => t.rows[1].margin - t.rows[0].margin));
    let verdict = 'No paired request scores yet';
    if (requests.length) {
      if (difference) verdict = (difference > 0 ? 'V5' : 'V4')+' captured '+Math.abs(difference)+' more request'+(Math.abs(difference) === 1 ? '' : 's');
      else if (hits[0] !== hits[1]) verdict = 'Requests tied · '+(hits[1] > hits[0] ? 'V5' : 'V4')+' woke more often';
      else if (success[0] === requests.length) verdict = 'Both caught every scored request. Try a quieter run.';
      else if (!hits[0]) verdict = 'Neither woke. Check playback or move closer.';
      else verdict = 'Both scored the same on wakes and requests';
    }
    const insight = !clean.length ? 'No unclipped pickup pairs with a room reading yet.' :
      Math.abs(delta) < .1 ? 'The median difference in pickup margin was under 0.1 dB.' :
        (delta > 0 ? 'V5' : 'V4')+' had '+Math.abs(delta).toFixed(1)+' dB more margin over room noise (median paired difference).';
    const counts = clean.length+' clean pickup pairs · '+wake.length+' wake pairs · '+
      (trials.length-usable.length)+' invalid pairs · '+(wake.length-requests.length)+' unscored transcripts';
    return {rows, verdict, insight, counts};
  }

  function plan(repeats) {
    return Array.from({length:3+3*repeats}, (_,i) => ({
      step:i+1, mode:i < 3 ? 'pickup' : 'wake', gain:i < 3 ? 0 : gains[(i-3) % 3]
    }));
  }

  async function load(context) {
    const response = await fetch('/assets/comparison-voice.pcm', {signal:AbortSignal.timeout(10000)});
    if (!response.ok) throw new Error('The built-in voice is unavailable. Choose a phone recording.');
    const data = new DataView(await response.arrayBuffer());
    if (data.byteLength !== 81600) throw new Error('The built-in recording is incomplete.');
    const buffer = context.createBuffer(1,data.byteLength/2,16000);
    const samples = buffer.getChannelData(0);
    for (let i=0; i<samples.length; i++) samples[i] = data.getInt16(i*2,true)/32768;
    return buffer;
  }

  return {summary, plan, load, label};
})();
