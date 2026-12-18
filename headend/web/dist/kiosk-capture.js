/* AudioWorklet: bounded, streaming mono resampling to 16 kHz PCM. */
'use strict';
class AdamCapture extends AudioWorkletProcessor {
  constructor(options) {
    super(); this.ratio = sampleRate / 16000; this.weight = 0; this.sum = 0;
    this.chunk = new Int16Array(320); this.used = 0; this.total = 0; this.done = false;
    this.continuous = options?.processorOptions?.continuous === true;
    this.port.onmessage = e => { if (e.data === 'finish') this.finish(); };
  }
  flush() {
    if (!this.used) return;
    const chunk = this.chunk.slice(0, this.used);
    this.port.postMessage({type:'frame', pcm:chunk}, [chunk.buffer]); this.used = 0;
  }
  finish() {
    if (this.done) return;
    this.done = true; this.flush(); this.port.postMessage({type:'done'});
  }
  process(inputs) {
    const input = inputs[0]?.[0];
    if (!this.done && input) for (const value of input) {
      let left = 1;
      while (left > 1e-8 && !this.done) {
        const take = Math.min(left, this.ratio - this.weight);
        this.sum += value * take; this.weight += take; left -= take;
        if (this.weight >= this.ratio - 1e-8) {
          this.chunk[this.used++] = Math.round(Math.max(-1, Math.min(1, this.sum / this.ratio)) * 32767);
          this.weight = this.sum = 0; this.total++;
          if (this.used === this.chunk.length) this.flush();
          if (!this.continuous && this.total >= 240000) this.finish();
        }
      }
    }
    // The node's output remains silent: never monitor microphone audio locally.
    return !this.done;
  }
}
registerProcessor('adam-capture', AdamCapture);
