"""Kiosk camera playback and gestures in Chrome with isolated map controls.

Uses synthetic video unless ADAM_KIOSK_CAMERA_CONFIG names a private config file.
"""
import asyncio
import base64
from contextlib import asynccontextmanager
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import av
import httpx
import numpy as np
import websockets

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.check_accounts_browser import free_port
from headend.clips import wav_bytes


def video_fixture():
    output=io.BytesIO()
    with av.open(output,'w',format='mp4',options={'movflags':'frag_keyframe+empty_moov+default_base_moof'}) as container:
        stream=container.add_stream('libx264',rate=15)
        stream.width=320;stream.height=240;stream.pix_fmt='yuv420p'
        stream.options={'preset':'ultrafast','tune':'zerolatency','g':'15'}
        for index in range(300):
            pixels=np.zeros((240,320,3),dtype=np.uint8);pixels[:,:,1]=80
            pixels[:,(index*3)%280:(index*3)%280+40,0]=240
            for packet in stream.encode(av.VideoFrame.from_ndarray(pixels,format='rgb24')):
                container.mux(packet)
        for packet in stream.encode():container.mux(packet)
    raw=output.getvalue();position=0;init=b'';fragments=[];fragment=b''
    while position<len(raw):
        size=int.from_bytes(raw[position:position+4],'big');kind=raw[position+4:position+8];box=raw[position:position+size]
        if kind in (b'ftyp',b'moov'):init+=box
        elif kind==b'moof':fragment=box
        elif kind==b'mdat':fragments.append(fragment+box)
        position+=size
    avcc=init.index(b'avcC')
    mime='video/mp4; codecs="avc1.'+init[avcc+5:avcc+8].hex()+'"'
    return mime,init,fragments


def serve(port):
    import uvicorn
    from headend.test_map_lights import MapLightTests
    fixture=MapLightTests();fixture.setUp();fixture.place();fixture.map.clock=__import__('time').monotonic
    from headend.stt import Transcript
    class Recognizer:
        def transcribe(self,utterance):return Transcript(utterance.session_id,'what time is it')
    fixture.app.state.jobs.provider=Recognizer()
    cameras=fixture.app.state.fleet.kiosk.cameras
    config=os.environ.get('ADAM_KIOSK_CAMERA_CONFIG')
    cameras.path.write_bytes(Path(config).read_bytes() if config else json.dumps(dict(
        frigate_url='http://192.168.1.50:5000',cameras=[dict(id='doorbell',name='Front doorbell',stream='doorbell_sub',detail_stream='doorbell')])).encode())
    opened=[]
    if not config:
        mime,init,fragments=video_fixture()
        @asynccontextmanager
        async def connect(url,**kwargs):
            opened.append(url.rsplit('=',1)[-1])
            class Socket:
                count=0
                async def send(self,message):pass
                async def recv(self):
                    self.count+=1
                    if self.count==1:return json.dumps(dict(type='mse',value=mime))
                    if self.count==2:return init
                    if self.count>3:await asyncio.sleep(.9)
                    if self.count-3<len(fragments):return fragments[self.count-3]
                    await asyncio.Future()
            yield Socket()
        cameras.connect=connect
    @fixture.app.get('/fixture/cameras')
    def state():
        return dict(active=sum(cameras.active.values()),opened=opened,actions=fixture.actions)
    try:uvicorn.run(fixture.app,host='127.0.0.1',port=port,lifespan='off',access_log=False)
    finally:fixture.tearDown()


async def check():
    port,debug=free_port(),free_port();base=f'http://127.0.0.1:{port}'
    flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
    artifacts=ROOT/'artifacts/kiosk-cameras';artifacts.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='adam-kiosk-cameras-') as scratch,(artifacts/'browser.log').open('w') as log:
        microphone=Path(scratch)/'microphone.wav'
        samples=np.concatenate([(4000*np.sin(np.arange(24000)*2*np.pi*440/16000)).astype('<i2'),np.zeros(24000,dtype='<i2')])
        microphone.write_bytes(wav_bytes(16000,samples))
        server=subprocess.Popen([sys.executable,__file__,'--serve',str(port)],cwd=ROOT,stdout=log,stderr=log,creationflags=flags)
        chrome=None
        try:
            for _ in range(100):
                try:
                    if httpx.get(base+'/api/health',timeout=.5).is_success:break
                except httpx.HTTPError:pass
                await asyncio.sleep(.2)
            else:raise RuntimeError('Fixture did not start')
            chrome=subprocess.Popen([os.environ.get('CHROME_BIN',r'C:\Program Files\Google\Chrome\Application\chrome.exe'),
                '--headless=new','--no-first-run','--remote-debugging-port='+str(debug),
                '--use-fake-device-for-media-stream','--use-file-for-fake-audio-capture='+str(microphone),
                '--user-data-dir='+scratch,base+'/kiosk'],stdout=log,stderr=log,creationflags=flags)
            for _ in range(100):
                try:
                    target=next(t for t in httpx.get(f'http://127.0.0.1:{debug}/json',timeout=.5).json() if t['type']=='page');break
                except (httpx.HTTPError,StopIteration):pass
                await asyncio.sleep(.2)
            async with websockets.connect(target['webSocketDebuggerUrl'],max_size=8*1024*1024) as ws:
                sequence=0;errors=[]
                async def cdp(method,params=None):
                    nonlocal sequence
                    sequence+=1;await ws.send(json.dumps(dict(id=sequence,method=method,params=params or {})))
                    while True:
                        response=json.loads(await ws.recv())
                        if response.get('method')=='Runtime.exceptionThrown':errors.append(response)
                        if response.get('id')==sequence:return response.get('result',{})
                async def js(code):
                    result=await cdp('Runtime.evaluate',dict(expression=code,awaitPromise=True,returnByValue=True,userGesture=True))
                    if 'exceptionDetails' in result:raise AssertionError(result)
                    return result.get('result',{}).get('value')
                async def until(code):
                    for _ in range(200):
                        if await js('Promise.resolve('+code+').then(Boolean)'):return
                        await asyncio.sleep(.1)
                    raise AssertionError((code,await js("({camera:document.querySelector('.camera-status')?.textContent,map:document.querySelector('#map').contentDocument?.body.innerText})"),errors))
                async def swipe(x,y,dx):
                    await cdp('Input.dispatchTouchEvent',dict(type='touchStart',touchPoints=[dict(x=x,y=y)]))
                    for fraction in (.25,.5,.75,1):
                        await cdp('Input.dispatchTouchEvent',dict(type='touchMove',touchPoints=[dict(x=x+dx*fraction,y=y)]));await asyncio.sleep(.04)
                    await cdp('Input.dispatchTouchEvent',dict(type='touchEnd',touchPoints=[]))
                async def fixture():return await js("fetch('/fixture/cameras').then(r=>r.json())")
                await cdp('Runtime.enable');await cdp('Page.enable')
                await cdp('Emulation.setDeviceMetricsOverride',dict(width=1180,height=820,deviceScaleFactor=1,mobile=False))
                await until("document.querySelector('#accessMessage')?.textContent.includes('Sign in')")
                await js("fetch('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:'admin',password:'test-only-password-123'})})")
                await cdp('Page.reload')
                await until("document.querySelector('.camera-card') && document.querySelector('#map').contentDocument?.querySelector('.light-marker')")
                assert (await fixture())['active']==0
                # Swiping from a light marker must change views without switching it.
                point=await js("(()=>{const a=document.querySelector('#map').getBoundingClientRect(),b=document.querySelector('#map').contentDocument.querySelector('.light-marker').getBoundingClientRect();return {x:a.x+b.x+b.width/2,y:a.y+b.y+b.height/2}})()")
                await swipe(point['x'],point['y'],-100)
                await until("!document.querySelector('#cameraPage').hidden")
                assert (await fixture())['actions']==[]
                await until("document.querySelector('video').currentTime>1 && document.querySelector('video').videoWidth>0")
                assert await js("!document.querySelector('#talk').disabled && document.querySelector('video').muted")
                assert (await fixture())['active']==1
                overview=await js("({width:document.querySelector('video').videoWidth,height:document.querySelector('video').videoHeight})")
                await cdp('Browser.setPermission',dict(permission={'name':'microphone'},setting='granted',origin=base))
                await js("document.querySelector('#wake').click()")
                await until("document.querySelector('#connection').textContent.includes('Hey Adam') && document.querySelector('video').currentTime>1")
                await js("document.querySelector('#wake').click();document.querySelector('#talk').click()")
                await until("document.querySelector('#transcript').textContent==='what time is it' && !document.querySelector('#play').hidden")
                assert await js("document.querySelector('video').currentTime>1 && !document.querySelector('video').paused")
                await js("document.querySelector('.camera-heading button').click()")
                await until("document.querySelector('.camera-heading button').textContent==='Back to overview' && document.querySelector('video').currentTime>1")
                detail=await js("({width:document.querySelector('video').videoWidth,height:document.querySelector('video').videoHeight})")
                if not os.environ.get('ADAM_KIOSK_CAMERA_CONFIG'):assert (await fixture())['opened'][:2]==['doorbell_sub','doorbell']
                shot=await cdp('Page.captureScreenshot',dict(format='png'));(artifacts/'camera-page.png').write_bytes(base64.b64decode(shot['data']))
                await js("document.querySelector('#darkenScreen').click()")
                await until("document.querySelector('#kioskSleep').hidden===false")
                await until("fetch('/fixture/cameras').then(r=>r.json()).then(r=>r.active===0)")
                await cdp('Input.dispatchTouchEvent',dict(type='touchStart',touchPoints=[dict(x=500,y=400)]))
                await cdp('Input.dispatchTouchEvent',dict(type='touchEnd',touchPoints=[]))
                await until("document.querySelector('#kioskSleep').hidden && document.querySelector('video').currentTime>1")
                await asyncio.sleep(.7)
                await swipe(400,400,130)
                await until("!document.querySelector('#mapPage').hidden")
                await until("fetch('/fixture/cameras').then(r=>r.json()).then(r=>r.active===0)")
                assert (await fixture())['actions']==[]
                await js("document.querySelector('#cameraTab').click()")
                await until("document.querySelector('video').currentTime>1")
                await js("Object.defineProperty(document,'hidden',{configurable:true,get:()=>true});document.dispatchEvent(new Event('visibilitychange'))")
                await until("fetch('/fixture/cameras').then(r=>r.json()).then(r=>r.active===0)")
                await js("delete document.hidden;document.dispatchEvent(new Event('visibilitychange'))")
                await until("document.querySelector('video').currentTime>1")
                await cdp('Emulation.setDeviceMetricsOverride',dict(width=390,height=844,deviceScaleFactor=1,mobile=True))
                assert await js('document.documentElement.scrollWidth<=innerWidth')
                await js("fetch('/api/auth/logout',{method:'POST'})")
                await until("!document.querySelector('#access').hidden")
                await until("fetch('/fixture/cameras').then(r=>r.json()).then(r=>r.active===0)")
                assert not errors,errors
                result=dict(swipe_both_directions=True,no_accidental_light_actions=True,video_decoded=True,overview=overview,detail=detail,
                    hidden_stops_stream=True,screensaver_stops_stream=True,wake_resumes=True,background_stops=True,
                    logout_revokes_stream=True,voice_controls_available=True,wake_with_video=True,spoken_reply_with_video=True,mobile_layout=True,javascript_errors=0)
                (artifacts/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
        finally:
            if chrome:
                subprocess.run(['taskkill','/PID',str(chrome.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=flags);chrome.wait(timeout=10)
            server.terminate();server.wait(timeout=10)


if __name__=='__main__':
    if '--serve' in sys.argv:serve(int(sys.argv[-1]))
    else:asyncio.run(check())
