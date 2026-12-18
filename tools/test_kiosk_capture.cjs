// Execute the actual worklet at common microphone sample rates.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const code = fs.readFileSync('headend/web/dist/kiosk-capture.js','utf8');
for (const rate of [16000,32000,44100,48000]) {
  let Capture;
  const messages=[];
  class Processor { constructor(){this.port={postMessage:message=>messages.push(message)};} }
  vm.runInNewContext(code,{AudioWorkletProcessor:Processor,sampleRate:rate,registerProcessor:(_,ctor)=>{Capture=ctor;}});
  const capture=new Capture();
  for(let offset=0;offset<rate*16;offset+=128) capture.process([[new Float32Array(128).fill(.25)]]);
  const frames=messages.filter(m=>m.type==='frame').flatMap(m=>Array.from(m.pcm));
  assert.equal(frames.length,240000,`15 second cap at ${rate} Hz`);
  assert.ok(frames.every(s=>Math.abs(s-8192)<=1),`continuous gain at ${rate} Hz`);
  assert.equal(messages.filter(m=>m.type==='done').length,1);
  capture.port.onmessage({data:'finish'});assert.equal(messages.filter(m=>m.type==='done').length,1);
  messages.length=0;
  const short=new Capture();short.process([[new Float32Array(128)]]);short.port.onmessage({data:'finish'});
  assert.equal(messages.at(-1).type,'done');
  assert.ok(messages[0].pcm.length>0 && messages[0].pcm.length<=128,'flushes final partial frame');
  messages.length=0;
  const continuous=new Capture({processorOptions:{continuous:true}});
  for(let offset=0;offset<rate*17;offset+=128) continuous.process([[new Float32Array(128).fill(.25)]]);
  assert.equal(messages.filter(m=>m.type==='done').length,0,'wake listening continues beyond 15 seconds');
  assert.ok(messages.filter(m=>m.type==='frame').reduce((n,m)=>n+m.pcm.length,0)>240000);
  continuous.port.onmessage({data:'finish'});
  assert.equal(messages.filter(m=>m.type==='done').length,1,'wake capture can be stopped explicitly');
}
console.log('Capture resampling, gain, partial frames, and 15-second bound passed at 16/32/44.1/48 kHz.');
