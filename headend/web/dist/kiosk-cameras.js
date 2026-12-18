'use strict';
(() => {
  const $ = id => document.getElementById(id);
  class CameraPlayer {
    constructor(camera, canRun) {
      this.camera=camera;this.canRun=canRun;this.epoch=0;this.attempts=0;this.quality='overview';
      this.card=document.createElement('article');this.card.className='camera-card';
      this.card.dataset.camera=camera.id;
      const header=document.createElement('div');header.className='camera-heading';
      const title=document.createElement('h2');title.textContent=camera.name;
      this.expand=document.createElement('button');this.expand.textContent='Enlarge';this.expand.hidden=!camera.detail;
      header.append(title,this.expand);
      this.video=document.createElement('video');this.video.muted=true;this.video.autoplay=true;
      this.video.playsInline=true;this.video.disableRemotePlayback=true;
      this.video.setAttribute('aria-label',camera.name+' live video');
      this.note=document.createElement('p');this.note.className='camera-status';this.note.setAttribute('role','status');
      this.retry=document.createElement('button');this.retry.textContent='Retry video';this.retry.hidden=true;
      this.retry.onclick=()=>{this.attempts=0;this.start();};
      this.play=document.createElement('button');this.play.textContent='Play video';this.play.hidden=true;
      this.play.onclick=()=>this.video.play().then(()=>{this.play.hidden=true;}).catch(()=>{this.note.textContent='Playback is paused. Tap Play video to try again.';});
      const footer=document.createElement('div');footer.className='camera-footer';footer.append(this.note,this.play,this.retry);
      this.card.append(header,this.video,footer);
    }
    stop() {
      this.epoch++;clearTimeout(this.reconnect);this.reconnect=null;clearInterval(this.watchdog);
      if(this.socket){this.socket.onclose=this.socket.onerror=this.socket.onmessage=null;this.socket.close();this.socket=null;}
      this.video.onplaying=this.video.onerror=null;this.video.pause();this.video.removeAttribute('src');this.video.load();
      if(this.objectUrl)URL.revokeObjectURL(this.objectUrl);this.objectUrl=null;
      this.queue=[];this.queuedBytes=0;this.source=null;this.buffer=null;
      this.note.textContent='Paused';this.retry.hidden=true;this.play.hidden=true;
    }
    start() {
      this.stop();if(!this.canRun())return;
      const Source=window.MediaSource || window.ManagedMediaSource;
      if(!Source){this.note.textContent='Live video needs a newer Safari or another supported browser.';return;}
      const epoch=this.epoch,current=()=>epoch===this.epoch && this.canRun();
      const fail=(message,retry=true)=>{
        if(!current())return;this.stop();this.note.textContent=message;
        if(retry && ++this.attempts<=4){
          this.note.textContent+=' Reconnecting…';this.reconnect=setTimeout(()=>this.start(),Math.min(15000,1000*2**(this.attempts-1)));
        }else this.retry.hidden=!retry;
      };
      this.note.textContent='Connecting…';this.source=new Source();
      const source=this.source;
      const flush=()=>{
        if(!current() || !this.buffer || this.buffer.updating || source.readyState!=='open')return;
        try {
          if(this.buffer.buffered.length && this.video.currentTime-this.buffer.buffered.start(0)>15){
            this.buffer.remove(this.buffer.buffered.start(0),this.video.currentTime-10);return;
          }
          if(this.queue.length){const packet=this.queue.shift();this.queuedBytes-=packet.byteLength;this.buffer.appendBuffer(packet);}
        }catch{fail('Video could not continue.');}
      };
      this.video.onerror=()=>fail('Video could not play.');
      this.video.onplaying=()=>{if(current()){this.note.textContent='Live · muted';this.play.hidden=true;}};
      source.addEventListener('sourceopen',()=>{
        if(!current() || this.socket)return;
        const url=new URL(`/api/kiosk/cameras/${encodeURIComponent(this.camera.id)}/stream`,location.href);
        url.protocol=location.protocol==='https:'?'wss:':'ws:';url.searchParams.set('quality',this.quality);
        const socket=new WebSocket(url);this.socket=socket;socket.binaryType='arraybuffer';
        socket.onmessage=event=>{
          if(!current())return;
          if(typeof event.data==='string'){
            try {
              const message=JSON.parse(event.data);
              if(this.buffer || message.type!=='mse' || !Source.isTypeSupported(message.value)){fail('This browser cannot play the camera format.',false);return;}
              this.buffer=source.addSourceBuffer(message.value);
              this.buffer.addEventListener('updateend',()=>{
                if(!current())return;
                flush();
                if(this.video.buffered.length){
                  const end=this.video.buffered.end(this.video.buffered.length-1);
                  if(end-this.video.currentTime>3)this.video.currentTime=Math.max(this.video.buffered.start(0),end-.5);
                  if(this.video.paused && !this.play.hidden)return;
                  if(this.video.paused)this.video.play().catch(()=>{if(current()){this.play.hidden=false;this.note.textContent='Tap Play video to start.';}});
                }
              });
              this.buffer.addEventListener('error',()=>fail('Video could not continue.'));
              flush();
            }catch{fail('Video could not start.');}
          }else{
            if(this.queuedBytes+event.data.byteLength>8*1024*1024 || this.queue.length>=64){fail('Video fell behind.');return;}
            this.queue.push(event.data);this.queuedBytes+=event.data.byteLength;flush();
          }
        };
        socket.onerror=()=>fail('Camera is unavailable.');
        socket.onclose=event=>{
          if(event.code===1008){fail('Your camera session ended. Sign in again.',false);document.dispatchEvent(new Event('adam-kiosk-camera-auth'));}
          else fail(event.code===1013?'Too many camera views are open.':'Camera is unavailable.');
        };
      },{once:true});
      this.objectUrl=URL.createObjectURL(source);this.video.src=this.objectUrl;
      this.video.play().catch(()=>{});
      let previous=0,lastProgress=performance.now(),playingSince=null;
      this.watchdog=setInterval(()=>{
        if(!current()){this.stop();return;}
        if(this.video.currentTime>previous+.05){
          previous=this.video.currentTime;lastProgress=performance.now();playingSince??=lastProgress;
          if(lastProgress-playingSince>10000)this.attempts=0;
        }else if(performance.now()-lastProgress>15000 && this.play.hidden)fail('Camera stopped sending video.');
      },2000);
    }
  }

  window.AdamKioskViews=class {
    constructor(screen,api) {
      this.screen=screen;this.api=api;this.enabled=false;this.page='map';this.players=[];this.expanded=null;
      $('mapTab').onclick=()=>this.select('map',true);$('cameraTab').onclick=()=>this.select('cameras',true);
      $('viewTabs').onkeydown=event=>{
        if(['ArrowLeft','ArrowRight','Home','End'].includes(event.key)){
          event.preventDefault();this.select(['ArrowLeft','Home'].includes(event.key)?'map':'cameras',true);
        }
      };
      this.gestures($('cameraPage'));
      $('map').addEventListener('load',()=>{
        const doc=$('map').contentDocument;if(!doc)return;
        const style=doc.createElement('style');style.textContent='html,body,.floor-surface,.light-marker{touch-action:pan-y pinch-zoom !important}';doc.head.append(style);
        this.gestures(doc);
      });
      document.addEventListener('adam-kiosk-screen',()=>this.sync());
      document.addEventListener('visibilitychange',()=>{this.gesture=null;this.sync();});
      window.addEventListener('offline',()=>this.sync());window.addEventListener('online',()=>this.sync());
      window.addEventListener('pagehide',()=>this.stop());
    }
    runnable(player) {
      return this.enabled && this.page==='cameras' && !this.screen.sleeping && !document.hidden && navigator.onLine && (!this.expanded || this.expanded===player);
    }
    async start() {
      this.enabled=true;this.select('map');
      try {
        const response=await this.api('/api/kiosk/cameras'),data=await response.json();if(!this.enabled)return;
        this.players.forEach(player=>player.stop());this.players=[];$('cameraList').replaceChildren();
        for(const camera of data.cameras){
          const player=new CameraPlayer(camera,()=>this.runnable(player));this.players.push(player);
          player.expand.onclick=()=>{
            this.expanded=this.expanded===player?null:player;
            this.players.forEach(p=>{
              p.stop();p.quality=this.expanded===p?'detail':'overview';
              p.card.hidden=!!this.expanded && this.expanded!==p;
              p.expand.textContent=this.expanded===p?'Back to overview':'Enlarge';
            });
            $('cameraList').classList.toggle('expanded',!!this.expanded);this.sync();
          };
          $('cameraList').append(player.card);
        }
        $('cameraEmpty').hidden=!!this.players.length;this.sync();
      }catch{if(this.enabled){$('cameraEmpty').hidden=false;$('cameraEmpty').textContent='Camera settings could not load. Reload to try again.';}}
    }
    stop(){this.enabled=false;this.gesture=null;this.players.forEach(player=>player.stop());}
    sync(){this.players.forEach(player=>{if(this.runnable(player)){if(!player.source && !player.reconnect)player.start();}else{player.stop();player.reconnect=null;}});}
    select(page,focus=false) {
      this.gesture=null;this.page=page;
      for(const [name,tab,panel] of [['map','mapTab','mapPage'],['cameras','cameraTab','cameraPage']]){
        const active=name===page;$(panel).hidden=!active;$(tab).setAttribute('aria-selected',String(active));$(tab).tabIndex=active?0:-1;
      }
      if(focus)$(page==='map'?'mapTab':'cameraTab').focus({preventScroll:true});
      this.sync();
    }
    gestures(target) {
      target.addEventListener('pointerdown',event=>{
        if(!event.isPrimary){this.gesture=null;return;}
        if(!this.enabled || this.screen.sleeping || event.pointerType==='mouse' || event.button!==0
          || event.target.closest('input,select,textarea,a,button:not(.light-marker)'))return;
        this.gesture={id:event.pointerId,x:event.clientX,y:event.clientY,time:performance.now()};
      },{capture:true});
      target.addEventListener('pointerup',event=>{
        const g=this.gesture;this.gesture=null;if(!g || g.id!==event.pointerId)return;
        const dx=event.clientX-g.x,dy=event.clientY-g.y;
        if(Math.abs(dx)<70 || Math.abs(dx)<Math.abs(dy)*2 || performance.now()-g.time>1200)return;
        event.preventDefault();event.stopImmediatePropagation();this.blockClickUntil=performance.now()+600;
        this.select(dx<0?'cameras':'map',true);
      },{capture:true});
      target.addEventListener('pointercancel',()=>{this.gesture=null;},{capture:true});
      target.addEventListener('click',event=>{
        if(performance.now()<(this.blockClickUntil||0)){event.preventDefault();event.stopImmediatePropagation();}
      },{capture:true});
    }
  };
})();
