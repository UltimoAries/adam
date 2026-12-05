'use strict';
let touchPair=null,touchPairChecking=false;
function clearTouchPairing(){
  touchPair=null;
  $('touchPairCode').textContent='';
  $('touchPairAddress').textContent='';
  $('touchPairStatus').textContent='';
  $('touchPairResult').hidden=true;
}
window.clearTouchPairing=clearTouchPairing;
window.renderTouchPairing=url=>{if(!$('touchPairUrl').value)$('touchPairUrl').value=url;};
$('touchPairForm').onsubmit=guard(async event=>{
  event.preventDefault();
  const button=event.target.querySelector('button');button.disabled=true;
  try{
    const result=await post('/api/pairing/codes',{name:$('touchPairName').value,url:$('touchPairUrl').value});
    if(!signedIn)return;
    touchPair=result;
    $('touchPairAddress').textContent=`Enter Pi address: ${result.ip}`;
    $('touchPairCode').textContent=`Code: ${result.code.slice(0,4)} ${result.code.slice(4)}`;
    $('touchPairStatus').textContent='Waiting for the speaker. Code expires in five minutes.';
    $('touchPairCancel').hidden=false;$('touchPairResult').hidden=false;
  }finally{button.disabled=false;}
});
$('touchPairCancel').onclick=guard(async()=>{
  const current=touchPair;if(!current)return;
  await api(`/api/pairing/codes/${current.id}`,{method:'DELETE'});
  if(touchPair===current)clearTouchPairing();
});
setInterval(async()=>{
  if(!signedIn){clearTouchPairing();return;}
  if(!touchPair||touchPairChecking)return;
  const current=touchPair;touchPairChecking=true;
  try{
    const result=await api(`/api/pairing/codes/${current.id}`);
    if(touchPair!==current||!signedIn)return;
    if(result.status!=='waiting'){
      touchPair=null;$('touchPairCode').textContent='';$('touchPairCancel').hidden=true;
      $('touchPairStatus').textContent=result.status==='paired'
        ?'Credentials issued. Check the speaker for confirmation; it will appear online after saving them.'
        :'Code expired or cancelled. Create a new code to continue.';
      if(result.status==='paired')await refresh();
    }
  }catch{
    if(touchPair===current)$('touchPairStatus').textContent='Connection interrupted. Checking again shortly.';
  }finally{touchPairChecking=false;}
},1500);
