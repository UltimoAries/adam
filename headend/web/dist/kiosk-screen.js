/* A visual screensaver only: the page and its wake microphone stay active. */
'use strict';
window.AdamKioskScreen = class {
  constructor(canSleep) {
    this.canSleep=canSleep; this.enabled=false; this.sleeping=false; this.blockUntil=0;
    this.content=document.querySelector('main'); this.overlay=document.getElementById('kioskSleep');
    this.idleMs=150000; this.timer=null;
    this.listen(document);
    document.getElementById('map').addEventListener('load',()=>{
      const doc=document.getElementById('map').contentDocument;
      if(doc)this.listen(doc); // Same-origin iframe events do not bubble to the kiosk.
    });
    document.getElementById('darkenScreen').onclick=()=>this.sleep();
    document.addEventListener('visibilitychange',()=>{
      this.gestureHeld=false;this.blockUntil=0;
      this.wake(); // Actual backgrounding still follows the kiosk's microphone policy.
    });
  }
  listen(doc) {
    for(const type of ['pointerdown','pointerup','pointercancel','click','keydown','keyup','touchstart','touchend','touchcancel','wheel']) {
      doc.addEventListener(type,event=>{
        if(!this.enabled)return;
        if(this.sleeping){
          event.preventDefault();event.stopImmediatePropagation();
          this.gestureHeld=['pointerdown','touchstart','keydown'].includes(type);
          this.wake();this.blockUntil=performance.now()+600;return;
        }
        if(this.gestureHeld || performance.now()<this.blockUntil){
          event.preventDefault();event.stopImmediatePropagation();
          if(['pointerup','pointercancel','touchend','touchcancel','keyup'].includes(type)){
            this.gestureHeld=false;this.blockUntil=performance.now()+600;
          }
          return;
        }
        if(['pointerdown','keydown','touchstart','wheel'].includes(type))this.activity();
      },{capture:true,passive:false});
    }
  }
  start(){this.enabled=true;this.activity();}
  stop(){this.enabled=false;this.wake();this.gestureHeld=false;this.blockUntil=0;}
  activity(){
    clearTimeout(this.timer);
    if(!this.enabled || this.sleeping || document.hidden)return;
    this.timer=setTimeout(()=>this.sleep(),this.idleMs);
  }
  sleep(){
    clearTimeout(this.timer);
    if(!this.enabled || this.sleeping || document.hidden)return;
    if(!this.canSleep()){this.activity();return;}
    this.sleeping=true;
    document.dispatchEvent(new Event('adam-kiosk-screen'));
    document.querySelectorAll('.voice-menu').forEach(menu=>{menu.open=false;});
    this.previousFocus=document.activeElement;
    this.content.inert=true;this.overlay.hidden=false;
    this.overlay.focus({preventScroll:true});
    requestAnimationFrame(()=>{if(this.sleeping)this.overlay.classList.add('dark');});
  }
  wake(){
    const wasSleeping=this.sleeping;this.sleeping=false;
    if(wasSleeping)document.dispatchEvent(new Event('adam-kiosk-screen'));
    this.overlay.classList.remove('dark');this.overlay.hidden=true;this.content.inert=false;
    if(wasSleeping && !document.hidden){
      const target=this.previousFocus;
      if(target?.isConnected && target.getClientRects().length && !target.disabled)target.focus({preventScroll:true});
      else document.getElementById('talk').focus({preventScroll:true});
    }
    this.activity();
  }
};
