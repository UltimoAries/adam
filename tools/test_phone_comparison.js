'use strict';
// Run with node --test tools/test_phone_comparison.js, no browser or speakers required.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assets = path.resolve(__dirname, '../headend/web/dist');
const source = fs.readFileSync(path.join(assets, 'phone-test.js'), 'utf8');
const phone = vm.runInNewContext(source + '\nPhoneTest');
const median = values => {
  const a = [...values].sort((x,y) => x-y);
  return (a[Math.floor((a.length-1)/2)] + a[Math.floor(a.length/2)]) / 2;
};

test('each cycle uses all three levels, after the three pickup trials', () => {
  for (const repeats of [1,3,5]) {
    const plan = phone.plan(repeats);
    assert.equal(plan.length, 3+3*repeats);
    assert.ok(plan.slice(0,3).every(t => t.mode === 'pickup' && t.gain === 0));
    plan.slice(3).forEach((trial,i) => {
      assert.equal(trial.mode, 'wake');
      assert.equal(trial.gain, [0,-6,-12][i%3]);
      assert.equal(trial.step, i+4);
    });
  }
  assert.equal(fs.statSync(path.join(assets,'comparison-voice.pcm')).size, 81600);
});

const wake = (...rows) => ({mode:'wake',rows,gain_db:0});
const hit = {status:'wake',matched:true};
const miss = {status:'miss'};
const bad = {status:'invalid'};

test('misses count, broken uploads exclude both, STT errors only exclude requests', () => {
  const result = phone.summary([
    wake(miss,hit), wake(miss,miss), wake(hit,bad), wake(hit,{status:'wake',matched:null}),
    wake({status:'wake',matched:false},hit)
  ], median);
  assert.equal(result.verdict,'V5 captured 2 more requests');
  assert.equal(result.rows[0][1].join(','),'0 / 3,2 / 3');
  assert.equal(result.rows[1][1].join(','),'2 / 4,3 / 4');
  assert.match(result.counts,/1 invalid pairs .* 1 unscored transcripts/);
});

test('pickup margin uses the median of paired differences and skips bad pairs', () => {
  const pickup = (a,b,clipped=0) => ({mode:'pickup',rows:[
    {status:'pickup',level:-40,noise:-40-a,margin:a,clipped},
    {status:'pickup',level:-40,noise:-40-b,margin:b,clipped:0}
  ]});
  const result = phone.summary([pickup(10,12),pickup(11,35),pickup(30,28),pickup(10,50,1)],median);
  assert.match(result.insight,/V5 had 2.0 dB more/);
  assert.match(result.counts,/3 clean pickup pairs/);
  assert.match(result.verdict,/No paired request scores/);
});

test('a tie or a total miss gives no false winner', () => {
  assert.match(phone.summary([wake(miss,miss)],median).verdict,/Neither woke/);
  assert.match(phone.summary([wake(hit,hit)],median).verdict,/Both caught/);
  assert.match(phone.summary([wake(hit,miss),wake(miss,hit)],median).verdict,/same/);
  assert.match(phone.summary([wake(hit,miss)],median).verdict,/V4 captured 1 more request$/);
});
