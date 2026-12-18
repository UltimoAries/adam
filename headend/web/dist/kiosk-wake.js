/* Local microphone + bounded worker queue. No audio leaves this browser here. */
'use strict';
window.AdamWake = class {
  constructor(onWake, onError) { this.onWake=onWake; this.onError=onError; this.active=false; }
  async start(context) {
    this.active=true; this.queue=[]; this.preroll=[]; this.pending=false;
    try {
      this.worker=new Worker('/assets/wake/worker.js');
      await new Promise((resolve,reject)=>{
        this.rejectStart=reject;
        this.timer=setTimeout(()=>reject(Error('Wake model took too long to load.')),30000);
        this.worker.onerror=()=>reject(Error('Wake model could not load.'));
        this.worker.onmessage=({data})=>data.type==='ready'?resolve():reject(Error(data.message||'Wake model unavailable.'));
        this.worker.postMessage({type:'init'});
      });
      clearTimeout(this.timer); this.rejectStart=null;
      if (!this.active) return;
      const stream=await navigator.mediaDevices.getUserMedia({video:false,audio:{channelCount:1,echoCancellation:true,noiseSuppression:false,autoGainControl:true}});
      if (!this.active || document.hidden) {stream.getTracks().forEach(t=>t.stop());return;}
      this.stream=stream;
      this.source=context.createMediaStreamSource(stream);
      this.capture=new AudioWorkletNode(context,'adam-capture',{processorOptions:{continuous:true}});
      this.source.connect(this.capture); this.capture.connect(context.destination);
      stream.getAudioTracks()[0].onended=()=>this.fail('Microphone disconnected. Enable Hey Adam to reconnect.');
      this.capture.onprocessorerror=()=>this.fail('Microphone processing stopped. Enable Hey Adam to retry.');
      this.worker.onerror=()=>this.fail('Wake detection stopped. Tap to speak is still available.');
      this.worker.onmessage=({data})=>{
        if (!this.active) return;
        clearTimeout(this.timer); this.pending=false;
        if(data.type==='error'){this.fail('Wake detection failed. Tap to speak is still available.');return;}
        if(data.detected){
          // Transfer the live stream without reopening it: no gap after "Hey Adam".
          const recording={stream:this.stream,source:this.source,capture:this.capture,frames:this.preroll.slice()};
          this.stream=this.source=this.capture=null; this.stop(); this.onWake(recording); return;
        }
        this.pump();
      };
      this.capture.port.onmessage=({data})=>{
        if(!this.active || data.type!=='frame')return;
        this.preroll.push(data.pcm); if(this.preroll.length>100)this.preroll.shift(); // 2 seconds
        this.queue.push(data.pcm);
        if(this.queue.length>50){this.fail('This browser cannot keep up with wake detection. Use Tap to speak.');return;}
        this.pump();
      };
    } catch(error) {
      if(this.active)this.fail(error.name==='NotAllowedError'?'Microphone permission was denied. Allow it in Safari, then enable Hey Adam again.':error.message);
    }
  }
  pump(){
    if(!this.active||this.pending||!this.queue.length)return;
    this.pending=true; const pcm=this.queue.shift().slice();
    this.timer=setTimeout(()=>this.fail('Wake detection stopped responding. Enable Hey Adam to retry.'),3000);
    this.worker.postMessage({type:'audio',pcm},[pcm.buffer]);
  }
  fail(message){this.stop();this.onError(message);}
  stop(){
    this.active=false;clearTimeout(this.timer);this.rejectStart?.(Error('Stopped'));this.rejectStart=null;
    this.worker?.terminate();this.capture?.disconnect();this.source?.disconnect();
    this.stream?.getTracks().forEach(t=>{t.onended=null;t.stop();});
    this.worker=this.capture=this.source=this.stream=null;this.queue=[];this.preroll=[];
  }
};
