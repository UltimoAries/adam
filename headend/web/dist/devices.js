'use strict';
(() => {
  const $=id=>document.getElementById(id);let devices=[],timer,busy=false,reading=false,active=false;
  const node=(tag,text,cls)=>{const n=document.createElement(tag);n.textContent=text;if(cls)n.className=cls;return n;};
  function notice(text){$('notice').textContent=text;$('notice').hidden=!text;}
  async function api(path,options={}){const response=await fetch(path,{signal:AbortSignal.timeout(30000),...options});if(response.status===401||response.status===403){active=false;devices=[];render();$('devicesContent').hidden=true;location.replace(response.status===401?'/?next=%2Fdevices':'/account');throw new Error('Sign in to continue.');}const data=await response.json();if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:'Request failed.');return data;}
  function render(){
    const search=$('deviceSearch').value.toLowerCase();$('deviceList').replaceChildren();
    for(const device of devices.filter(d=>d.name.toLowerCase().includes(search))){const card=node('section','', 'panel device-card');card.dataset.entity=device.entity_id;card.append(node('h2',device.name),node('p',device.state==='unavailable'?'Status unavailable':device.state));
      const actions=node('div','', 'actions');for(const action of device.actions){const button=node('button',action==='on'?'Turn on':'Turn off');button.disabled=busy||reading;button.onclick=()=>control(device,action);actions.append(button);}card.append(actions);$('deviceList').append(card);}
    if(!$('deviceList').children.length)$('deviceList').append(node('p',devices.length?'No matching devices.':'No enabled devices are available.'));
    $('refreshDevices').disabled=busy||reading;
  }
  async function refresh(){
    clearTimeout(timer);if(!active||document.hidden||busy||reading)return;
    reading=true;render();
    try{const data=await api('/api/family/devices');devices=data.devices;$('deviceStatus').textContent=data.message||('Updates about every minute. Last update '+new Date(data.last_refresh*1000).toLocaleTimeString());}
    catch(error){devices=devices.map(d=>({...d,state:'unavailable',actions:[]}));$('deviceStatus').textContent='Could not refresh device status.';notice(error.message);}
    finally{reading=false;render();if(active)timer=setTimeout(refresh,10000);}
  }
  async function control(device,action){
    if(busy||reading||!active)return;const playAnswer=window.replyAudio.begin();$('devicePlayback').replaceChildren();busy=true;clearTimeout(timer);render();notice('Sending command…');
    try{const result=await api('/api/family/devices/'+encodeURIComponent(device.entity_id)+'/actions',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action})});notice(result.text);playAnswer($('devicePlayback'),result);devices=devices.map(d=>d.entity_id===device.entity_id?{...d,state:result.state||'unavailable'}:d);}
    catch(error){notice(error.message+' Check device status before trying again.');}
    finally{busy=false;render();timer=setTimeout(refresh,5000);}
  }
  $('deviceSearch').oninput=render;$('refreshDevices').onclick=refresh;
  document.addEventListener('visibilitychange',()=>{clearTimeout(timer);if(document.hidden){devices=devices.map(d=>({...d,state:'unavailable',actions:[]}));render();}else refresh();});
  fetch('/api/auth/status').then(r=>r.json()).then(auth=>{if(!auth.authenticated){$('signIn').hidden=false;return;}if(auth.user.must_change_password){location.replace('/account');return;}$('deviceAudio').hidden=auth.user.role==='viewer';if(auth.user.role==='controller')window.replyAudio.useDeviceVoice();active=true;$('devicesContent').hidden=false;$('deviceIdentity').textContent=auth.user.role==='viewer'?'View-only access.':'Monitor devices and switch them on or off.';return refresh();}).catch(e=>notice(e.message));
})();
