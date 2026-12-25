"""Real browser AudioWorklet capture against isolated STT/HA/speech fixtures."""
import asyncio
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import httpx
import numpy as np
import websockets

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.check_accounts_browser import free_port
from headend.clips import wav_bytes


def serve(port):
    import uvicorn
    from headend.test_map_lights import MapLightTests
    from headend.stt import Transcript
    from headend.conversation import ConversationSettings
    from headend.test_reply_stream import event
    fixture = MapLightTests(); fixture.setUp()
    fixture.place(); fixture.map.clock = time.monotonic
    recordings = []
    conversation, release = threading.Event(), threading.Event()
    class Recognizer:
        def transcribe(self, utterance):
            recordings.append(len(utterance.pcm))
            if conversation.is_set():
                return Transcript(utterance.session_id, 'Tell me about clouds.')
            return Transcript(utterance.session_id, 'turn on Living Room' if len(recordings)==1 else 'Hey Adam, turn off Living Room')
    fixture.app.state.jobs.provider = Recognizer()

    @fixture.app.post('/api/fixture/kiosk/conversation')
    def hold_tail():
        fleet = fixture.app.state.fleet
        class Model(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield event('Clouds contain droplets. Some')
                await asyncio.to_thread(release.wait, 12)
                yield event(' bring rain.', True)
        fleet.conversation.transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=Model()))
        fleet.conversation.save(ConversationSettings(enabled=True, remote_timeout_seconds=15))
        fleet.queries.sentence_synthesizer = lambda voice: fleet.speech.synthesize
        conversation.set()
        return True

    @fixture.app.post('/api/fixture/kiosk/release')
    def release_tail():
        release.set()
        return True

    @fixture.app.get('/api/fixture/kiosk')
    def results():
        return dict(actions=fixture.actions, recordings=recordings, clips=fixture.app.state.store.list())
    try:
        uvicorn.run(fixture.app, host='127.0.0.1', port=port, lifespan='off', access_log=False)
    finally:
        fixture.tearDown()


async def check(wake_audio=None):
    port, debug = free_port(), free_port(); base = f'http://127.0.0.1:{port}'
    chrome_path = os.environ.get('CHROME_BIN') or shutil.which('chromium') or r'C:\Program Files\Google\Chrome\Application\chrome.exe'
    artifacts = ROOT/'artifacts'/'kiosk'; artifacts.mkdir(parents=True, exist_ok=True)
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    with tempfile.TemporaryDirectory(prefix='adam-kiosk-browser-') as scratch, (artifacts/'browser.log').open('w') as log:
        tone = Path(scratch)/'microphone.wav'
        samples = np.concatenate([(4000*np.sin(np.arange(24000)*2*np.pi*440/16000)).astype('<i2'), np.zeros(24000,dtype='<i2')])
        tone.write_bytes(wav_bytes(16000,samples))
        if wake_audio: tone.write_bytes(Path(wake_audio).read_bytes())
        server = subprocess.Popen([sys.executable,__file__,'--serve',str(port)],cwd=ROOT,stdout=log,stderr=log,creationflags=flags)
        chrome = None
        try:
            for _ in range(100):
                try:
                    if httpx.get(base+'/api/health',timeout=.5).is_success: break
                except httpx.HTTPError: pass
                await asyncio.sleep(.2)
            else: raise RuntimeError('Fixture failed to start')
            chrome = subprocess.Popen([chrome_path,'--headless=new','--no-sandbox','--remote-debugging-port='+str(debug),
                '--user-data-dir='+scratch+'/profile','--no-first-run',
                '--use-fake-device-for-media-stream','--use-file-for-fake-audio-capture='+str(tone),base+'/kiosk'],
                stdout=log,stderr=log,creationflags=flags)
            for _ in range(100):
                try:
                    target = next(t for t in httpx.get(f'http://127.0.0.1:{debug}/json',timeout=.5).json() if t['type']=='page')
                    break
                except (httpx.HTTPError,StopIteration): pass
                await asyncio.sleep(.2)
            else: raise RuntimeError('Chrome failed to start')
            async with websockets.connect(target['webSocketDebuggerUrl'],max_size=8*1024*1024) as ws:
                seq, errors = 0, []
                async def cdp(method, params=None):
                    nonlocal seq
                    seq+=1; await ws.send(json.dumps(dict(id=seq,method=method,params=params or {})))
                    while True:
                        response=json.loads(await ws.recv())
                        if response.get('method')=='Runtime.exceptionThrown': errors.append(response)
                        if response.get('id')==seq:
                            if 'error' in response: raise RuntimeError(response)
                            return response.get('result',{})
                async def js(expression):
                    result=await cdp('Runtime.evaluate',dict(expression=expression,awaitPromise=True,returnByValue=True,userGesture=True))
                    if 'exceptionDetails' in result: raise RuntimeError(result)
                    return result.get('result',{}).get('value')
                async def until(expression):
                    for _ in range(150):
                        if await js('Boolean('+expression+')'): return
                        await asyncio.sleep(.1)
                    raise AssertionError((expression,await js("document.querySelector('#status')?.textContent"),errors))
                async def click(selector):
                    point=await js(f"(()=>{{const r=document.querySelector({json.dumps(selector)}).getBoundingClientRect();return {{x:r.x+r.width/2,y:r.y+r.height/2}};}})()")
                    await cdp('Input.dispatchMouseEvent',dict(type='mousePressed',button='left',clickCount=1,**point))
                    await cdp('Input.dispatchMouseEvent',dict(type='mouseReleased',button='left',clickCount=1,**point))
                await cdp('Runtime.enable');await cdp('Page.enable'); await cdp('Emulation.setDeviceMetricsOverride',dict(width=1180,height=820,deviceScaleFactor=1,mobile=False))
                # Capture only the production 150-second idle timer. Expire its
                # real callback on demand without speeding up audio or networking.
                await cdp('Page.addScriptToEvaluateOnNewDocument',dict(source="""
                  window.idleTimers=new Map();const realSet=window.setTimeout,realClear=window.clearTimeout;
                  window.setTimeout=(fn,ms,...args)=>{const id=realSet(fn,ms,...args);if(ms===150000)idleTimers.set(id,fn);return id};
                  window.clearTimeout=id=>{idleTimers.delete(id);return realClear(id)};
                  window.expireIdle=()=>{if(idleTimers.size!==1)throw Error('Expected one 150-second idle timer');const [id,fn]=[...idleTimers][0];clearTimeout(id);fn()};
                  const realInterval=window.setInterval;window.setInterval=(fn,ms,...args)=>{if(ms===30000)window.checkSessionNow=fn;return realInterval(fn,ms,...args)};
                """))
                await until("document.querySelector('#accessMessage')?.textContent.includes('Sign in')")
                await js("fetch('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:'admin',password:'test-only-password-123'})})")
                await cdp('Page.reload')
                await until("document.querySelector('#map')?.contentDocument?.querySelector('.light-marker')")
                assert await js("!!document.querySelector('#map').contentDocument.querySelector('#kioskChristmas') === (new Date().getMonth() === 11)")
                await cdp('Page.navigate', dict(url=base+'/kiosk?christmas=off'))
                await until("document.querySelector('#talk') && !document.querySelector('#talk').disabled")
                await until("document.querySelector('#map').contentDocument?.querySelector('.light-marker')")
                assert await js("!document.querySelector('#map').contentDocument.querySelector('#kioskChristmas')")
                assert await js("document.querySelector('#map').contentDocument.querySelector('#moveMode').hidden")
                assert await js('idleTimers.size===1')
                # Activity in the iframe replaces the idle deadline.
                assert await js("(()=>{const before=[...idleTimers.keys()][0];document.querySelector('#map').contentDocument.body.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true}));return idleTimers.size===1 && [...idleTimers.keys()][0]!==before})()")
                await js('expireIdle()')
                await until("!document.querySelector('#kioskSleep').hidden && getComputedStyle(document.querySelector('#kioskSleep')).opacity==='1' && document.querySelector('main').inert")
                shot=await cdp('Page.captureScreenshot',{'format':'png'});(artifacts/'ipad-kiosk-dark.png').write_bytes(base64.b64decode(shot['data']))
                # A touch where a light sits must wake only, including the follow-on click.
                point=await js("(()=>{const f=document.querySelector('#map'),a=f.getBoundingClientRect(),b=f.contentDocument.querySelector('.light-marker').getBoundingClientRect();return {x:a.x+b.x+b.width/2,y:a.y+b.y+b.height/2}})()")
                await cdp('Input.dispatchTouchEvent',dict(type='touchStart',touchPoints=[point]))
                await asyncio.sleep(.7) # A held wake gesture must not click through either.
                await cdp('Input.dispatchTouchEvent',dict(type='touchEnd',touchPoints=[]))
                assert await js("document.querySelector('#kioskSleep').hidden && !document.querySelector('main').inert")
                result=await js("fetch('/api/fixture/kiosk').then(r=>r.json())")
                assert result['actions']==result['recordings']==[],result
                await asyncio.sleep(.7)
                # Permission failure sends nothing.
                await cdp('Browser.setPermission',dict(permission={'name':'microphone'},setting='denied',origin=base))
                await click('#talk'); await until("document.querySelector('#status').textContent.includes('permission was denied')")
                await click('#wake'); await until("document.querySelector('#status').textContent.includes('permission was denied') && document.querySelector('#wake').getAttribute('aria-pressed')==='false'")
                await cdp('Browser.setPermission',dict(permission={'name':'microphone'},setting='granted',origin=base))
                await click('#talk'); await until("document.querySelector('#talk').dataset.recording==='true'")
                await js('expireIdle()')
                assert await js("document.querySelector('#kioskSleep').hidden"),'must not sleep while recording'
                await click('#cancel'); await asyncio.sleep(.4)
                result=await js("fetch('/api/fixture/kiosk').then(r=>r.json())")
                assert result['recordings']==[],result
                await click('#talk'); await until("document.querySelector('#answer').textContent.toLowerCase().includes('on')")
                await until("!document.querySelector('#play').hidden")
                result=await js("fetch('/api/fixture/kiosk').then(r=>r.json())")
                assert len(result['actions'])==len(result['recordings'])==1,result
                assert 3200<=result['recordings'][0]<=480000,result
                assert result['clips']==[],result
                # Home history includes browser commands and replies without recording links.
                await js("(()=>{const frame=document.createElement('iframe');frame.id='historyFixture';frame.src='/';document.body.append(frame)})()")
                await until("document.querySelector('#historyFixture').contentDocument?.querySelector('#sessions .title')?.textContent==='Tablet / browser'")
                assert await js("(()=>{const row=document.querySelector('#historyFixture').contentDocument.querySelector('#sessions [data-id]');return row.querySelector('p').textContent==='turn on Living Room' && row.querySelector('small').textContent.includes('Browser voice') && row.querySelector('.query-reply').textContent.includes('Answer') && !row.querySelector('audio,.archive-link')})()")
                await js("document.querySelector('#historyFixture').remove()")
                # Wake mode uses the real shipped WASM and the same fake command sink.
                # Track microphone lifetime independently of UI labels.
                await js("window.testStreams=[]; window.originalMic=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices); navigator.mediaDevices.getUserMedia=async options=>{const s=await originalMic(options);testStreams.push(s);return s;}")
                await click('#wake')
                await until("document.querySelector('#connection').textContent.includes('Hey Adam')")
                # Darkening must not suspend the audio context or release the mic.
                await js('expireIdle()')
                assert await js("!document.querySelector('#kioskSleep').hidden && testStreams.some(s=>s.getTracks().some(t=>t.readyState==='live'))")
                if wake_audio:
                    await until("document.querySelector('#talk').dataset.recording==='true'")
                    assert await js("document.querySelector('#kioskSleep').hidden && !document.querySelector('main').inert"),'wake word must reveal the kiosk'
                    await until("document.querySelector('#talk').dataset.recording==='false' && !document.querySelector('#play').hidden")
                    await until("document.querySelector('#connection').textContent.includes('Hey Adam')")
                    result=await js("fetch('/api/fixture/kiosk').then(r=>r.json())")
                    assert len(result['actions'])==len(result['recordings'])==2,result
                    assert 3200<=result['recordings'][-1]<=480000,result
                else:
                    await asyncio.sleep(1)
                    assert await js("!document.querySelector('#kioskSleep').hidden && testStreams.some(s=>s.getTracks().some(t=>t.readyState==='live'))")
                    result=await js("fetch('/api/fixture/kiosk').then(r=>r.json())")
                    assert len(result['actions'])==1,result
                    await click('#kioskSleep');await asyncio.sleep(.7)
                await click('#wake')
                assert await js("testStreams.every(s=>s.getTracks().every(t=>t.readyState==='ended'))")
                # Backgrounding disables opted-in listening and stops all tracks.
                await click('#wake'); await until("document.querySelector('#connection').textContent.includes('Hey Adam')")
                await js("Object.defineProperty(document,'hidden',{configurable:true,get:()=>true}); document.dispatchEvent(new Event('visibilitychange'))")
                assert await js("document.querySelector('#wake').getAttribute('aria-pressed')==='false' && testStreams.every(s=>s.getTracks().every(t=>t.readyState==='ended'))")
                await js("delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))")
                # Manual darkening and session expiry both work with the overlay.
                await js("document.querySelector('#darkenScreen').click()")
                assert await js("!document.querySelector('#kioskSleep').hidden")
                await click('#kioskSleep');await asyncio.sleep(.7)
                assert await js('document.documentElement.scrollWidth<=innerWidth')
                screenshot=await cdp('Page.captureScreenshot',{'format':'png'}); (artifacts/'ipad-kiosk.png').write_bytes(base64.b64decode(screenshot['data']))
                if not wake_audio:
                    assert await js("fetch('/api/fixture/kiosk/conversation',{method:'POST'}).then(r=>r.ok)")
                    await js("""window.replyStarts=[]; window.replyEnds=[];
                        const originalStart=AudioBufferSourceNode.prototype.start;
                        AudioBufferSourceNode.prototype.start=function(...args){
                            replyStarts.push(performance.now());
                            this.addEventListener('ended',()=>replyEnds.push(performance.now()));
                            return originalStart.apply(this,args);
                        };""")
                    await click('#wake'); await until("document.querySelector('#connection').textContent.includes('Hey Adam')")
                    await click('#talk')
                    await until("replyEnds.length===1")
                    # Leave a gap longer than the wake cooldown while the model is blocked.
                    await asyncio.sleep(1.4)
                    assert await js("replyStarts.length===1 && document.querySelector('#connection').textContent==='Microphone off' && document.querySelector('#answer').textContent==='—'")
                    await js("fetch('/api/fixture/kiosk/release',{method:'POST'})")
                    await until("replyEnds.length===2 && !document.querySelector('#play').hidden")
                    await until("document.querySelector('#connection').textContent.includes('Hey Adam')")
                    assert await js("performance.now()-replyEnds[1]>=1150 && replyStarts.length===2")
                    await click('#wake')
                    await js("document.querySelector('#play').click()")
                    await until("replyEnds.length===3")
                # Replay is audio only. Reload cannot repeat an action.
                previous_page = await js("performance.timeOrigin")
                await js("history.replaceState(null, '', '/kiosk?christmas=classic')")
                await click('#play'); await cdp('Page.reload')
                await until(f"performance.timeOrigin !== {previous_page} && window.idleTimers?.size===1 && document.querySelector('#talk') && !document.querySelector('#talk').disabled")
                await until("document.querySelector('#map').contentDocument?.querySelector('#kioskChristmas image')")
                assert await js("""(() => {
                    const doc = document.querySelector('#map').contentDocument;
                    const layer = doc.getElementById('kioskChristmas'), marker = doc.querySelector('.light-marker');
                    const rect = marker.getBoundingClientRect();
                    return layer.getAttribute('aria-hidden') === 'true' && getComputedStyle(layer).pointerEvents === 'none'
                        && doc.elementFromPoint(rect.x + rect.width/2, rect.y + rect.height/2)?.closest('.light-marker') === marker;
                })()""")
                await cdp('Emulation.setDeviceMetricsOverride',dict(width=390,height=844,deviceScaleFactor=1,mobile=True))
                assert await js('document.documentElement.scrollWidth<=innerWidth')
                await js('expireIdle()')
                assert await js("!document.querySelector('#kioskSleep').hidden")
                await js("fetch('/api/auth/logout',{method:'POST'})")
                await js('checkSessionNow()'); await until("!document.querySelector('#access').hidden")
                assert await js("document.querySelector('#kioskSleep').hidden && !document.querySelector('main').inert")
                assert await js("document.querySelector('#map').hidden")
                assert not errors,errors
                print(json.dumps(dict(capture=True,silence_endpoint=True,spoken_reply=True,cancel=True,permission_denied=True,
                    reload=True,revoked_session=True,ipad_layout=True,mobile=True,wake_enabled=True,wake_command=bool(wake_audio),
                    wake_teardown=True,wake_background=True,auto_darken=True,map_activity=True,touch_wake_only=True,
                    wake_while_dark=bool(wake_audio),early_conversation=not wake_audio,device_actions=2 if wake_audio else 1,javascript_errors=0)))
        finally:
            if chrome:
                if os.name=='nt': subprocess.run(['taskkill','/PID',str(chrome.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=flags)
                else: chrome.terminate()
                chrome.wait(timeout=10)
            server.terminate();server.wait(timeout=10)


if __name__=='__main__':
    if '--serve' in sys.argv: serve(int(sys.argv[-1]))
    else: asyncio.run(check(sys.argv[sys.argv.index('--wake-audio')+1] if '--wake-audio' in sys.argv else None))
