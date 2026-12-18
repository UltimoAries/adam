"""Exercise model routing, personality editing and text auditions against fake services."""
import asyncio
import base64
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile

import httpx
import websockets

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def serve(port):
    import uvicorn
    from headend.test_pairing import PairingTests
    fixture = PairingTests()
    fixture.setUp()
    from headend.processing import ProcessingSettings
    calls=[]
    async def handle(request):
        calls.append((request.method,request.url.path))
        if request.url.host=='slow.test':await asyncio.sleep(.4)
        if request.url.host=='offline.test':raise httpx.ConnectError('offline',request=request)
        if request.url.path=='/api/tags':
            return httpx.Response(200,json={'models':[{'name':'adam-phone:latest','capabilities':['completion','thinking']},{'name':'other:latest'}]})
        if request.url.path=='/api/ps':return httpx.Response(200,json={'models':[{'name':'adam-phone:latest'}]})
        if request.url.path=='/v1/models' and request.url.host=='both.test':
            return httpx.Response(200,json={'data':[{'id':'whisper','task':'automatic-speech-recognition'}]})
        if request.url.path=='/api/chat':
            prompt=json.loads(request.content)['messages'][0]['content']
            answer='Quietly witty.' if 'BROWSER STYLE CHECK' in prompt else 'Of course.'
            return httpx.Response(200,json={'done':True,'message':{'role':'assistant','content':answer}})
        return httpx.Response(404)
    fixture.app.state.model_services.transport=httpx.MockTransport(handle)
    fixture.app.state.fleet.conversation.transport=httpx.MockTransport(handle)
    fixture.app.state.processing.save(ProcessingSettings(mode='conversation_only',host_url='http://phone.test',conversation_model='adam-phone:latest'))
    @fixture.app.get('/api/fixture/model-calls')
    def model_calls():return calls
    try:
        uvicorn.run(fixture.app, host='127.0.0.1', port=port, lifespan='off', access_log=False)
    finally:
        fixture.tearDown()


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


async def check():
    port, debug = free_port(), free_port()
    base = f'http://127.0.0.1:{port}'
    chrome_path = os.environ.get('CHROME_BIN') or shutil.which('chromium') or r'C:\Program Files\Google\Chrome\Application\chrome.exe'
    artifacts = Path(os.environ.get('ADAM_MODEL_HOST_ARTIFACTS', ROOT/'artifacts'/'model-host'))
    artifacts.mkdir(parents=True, exist_ok=True)
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    with tempfile.TemporaryDirectory(prefix='adam-host-browser-') as profile, (artifacts/'browser.log').open('w') as log:
        server = subprocess.Popen([sys.executable,__file__,'--serve',str(port)],cwd=ROOT,stdout=log,stderr=log,creationflags=flags)
        chrome = None
        try:
            for _ in range(100):
                try:
                    if httpx.get(base+'/api/health',timeout=.5).is_success:
                        break
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(.2)
            else:
                raise RuntimeError('Fixture did not start')
            chrome = subprocess.Popen([chrome_path,'--headless=new','--no-sandbox','--remote-debugging-port='+str(debug),
                '--user-data-dir='+profile,'--no-first-run',base],stdout=log,stderr=log,creationflags=flags)
            for _ in range(100):
                try:
                    target = next(t for t in httpx.get(f'http://127.0.0.1:{debug}/json',timeout=.5).json() if t['type']=='page')
                    break
                except (httpx.HTTPError,StopIteration):
                    pass
                await asyncio.sleep(.2)
            else:
                raise RuntimeError('Chrome did not start')
            async with websockets.connect(target['webSocketDebuggerUrl'],max_size=8*1024*1024) as ws:
                seq, errors = 0, []

                async def cdp(method,params=None):
                    nonlocal seq
                    seq += 1
                    await ws.send(json.dumps(dict(id=seq,method=method,params=params or {})))
                    while True:
                        reply=json.loads(await ws.recv())
                        if reply.get('method')=='Runtime.exceptionThrown':
                            errors.append(reply)
                        if reply.get('id')==seq:
                            if 'error' in reply:
                                raise RuntimeError(reply)
                            return reply.get('result',{})

                async def js(expression):
                    result=await cdp('Runtime.evaluate',dict(expression=expression,awaitPromise=True,returnByValue=True))
                    if 'exceptionDetails' in result:
                        raise RuntimeError(result)
                    return result.get('result',{}).get('value')

                async def until(expression):
                    for _ in range(150):
                        if await js(expression):
                            return
                        await asyncio.sleep(.1)
                    raise AssertionError(expression)

                await cdp('Runtime.enable')
                await until("document.readyState==='complete'")
                await js("fetch('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:'admin',password:'test-password-12345'})}).then(r=>r.json())")
                await cdp('Page.navigate',{'url':base+'/models'})
                await until("document.querySelector('#processingForm')?.hidden===false && !document.querySelector('#refreshModels').disabled")
                assert await js("document.querySelector('#mode').value==='conversation_only'")
                assert await js("document.querySelector('#host_url').value==='http://phone.test'")
                assert await js("document.querySelector('#stt_model').disabled")
                assert await js("document.querySelector('#hostCapabilities').textContent.includes('keep recognition on the Pi')")
                assert await js("document.querySelector('#conversation_model-help').textContent.includes('Selected model is loaded')")
                # A routine save preserves local recognition for a phone host.
                await js("document.querySelector('#processingForm').requestSubmit()")
                await until("!document.querySelector('#saveProcessing').disabled && document.querySelector('#notice').textContent.startsWith('Saved.')")
                assert await js("fetch('/api/processing/settings').then(r=>r.json()).then(s=>s.mode==='conversation_only'&&s.stt_mode==='local')")
                # Failed discovery keeps the selected model and saved routing.
                await js("document.querySelector('#host_url').value='http://offline.test';document.querySelector('#refreshModels').click()")
                await until("!document.querySelector('#refreshModels').disabled")
                assert await js("document.querySelector('#conversation_model').value==='adam-phone:latest'")
                assert await js("document.querySelector('#conversation_model-help').textContent.includes('selection is unchanged')")
                # A response for an old address must not recommend or change the new one.
                await js("document.querySelector('#host_url').value='http://slow.test';document.querySelector('#refreshModels').click();document.querySelector('#host_url').value='http://both.test';document.querySelector('#host_url').dispatchEvent(new Event('input'))")
                await until("!document.querySelector('#refreshModels').disabled")
                assert await js("document.querySelector('#useDetectedMode').hidden")
                await js("document.querySelector('#refreshModels').click()")
                await until("!document.querySelector('#refreshModels').disabled && !document.querySelector('#useDetectedMode').hidden")
                await js("document.querySelector('#useDetectedMode').click()")
                assert await js("document.querySelector('#mode').value==='prefer_remote' && !document.querySelector('#stt_model').disabled")
                assert await js("fetch('/api/processing/settings').then(r=>r.json()).then(s=>s.mode==='conversation_only')")
                await js("document.querySelector('#stt_model').value='whisper';document.querySelector('#processingForm').requestSubmit()")
                await until("!document.querySelector('#saveProcessing').disabled && !document.querySelector('#refreshModels').disabled")
                assert await js("fetch('/api/processing/settings').then(r=>r.json()).then(s=>s.mode==='prefer_remote'&&s.stt_mode==='prefer_remote')")
                # Show the phone configuration for layout verification.
                await js("document.querySelector('#host_url').value='http://phone.test';document.querySelector('#mode').value='conversation_only';document.querySelector('#mode').dispatchEvent(new Event('change'));document.querySelector('#refreshModels').click()")
                await until("!document.querySelector('#refreshModels').disabled")
                assert await js("fetch('/api/fixture/model-calls').then(r=>r.json()).then(c=>c.length>0 && c.every(x=>x[0]==='GET'))")
                # The personality editor saves separately from pending routing changes.
                assert await js("document.querySelector('#personality').value.includes('butler')")
                await js("document.querySelector('#personality').value='BROWSER STYLE CHECK';document.querySelector('#personality').dispatchEvent(new Event('input'));document.querySelector('#conversation-sample').selectedIndex=1;document.querySelector('#conversation-sample').dispatchEvent(new Event('change'));document.querySelector('#testConversation').click()")
                assert await js("document.querySelector('#conversation-question').value==='Good morning, Adam.' && document.querySelector('#conversation-answer').textContent.includes('Save your personality')")
                await js("document.querySelector('#savePersonality').click()")
                await until("!document.querySelector('#savePersonality').disabled")
                assert await js("fetch('/api/processing/settings').then(r=>r.json()).then(s=>s.mode==='prefer_remote')")
                await js("document.querySelector('#testConversation').click()")
                await until("!document.querySelector('#testConversation').disabled")
                assert await js("!document.querySelector('#browserSpeak').checked && document.querySelector('#conversation-playback button')?.textContent==='Play reply'")
                assert await js("document.querySelector('#conversation-answer').textContent==='Quietly witty.' && document.querySelector('#conversation-provider').textContent.includes('Model host')")
                await cdp('Page.navigate',{'url':base+'/models'})
                await until("document.querySelector('#processingForm')?.hidden===false && !document.querySelector('#refreshModels').disabled")
                assert await js("document.querySelector('#personality').value==='BROWSER STYLE CHECK'")
                await js("document.querySelector('#resetPersonality').click()")
                assert await js("document.querySelector('#personality').value.includes('butler')")
                assert await js("fetch('/api/conversation/personality').then(r=>r.json()).then(s=>s.personality==='BROWSER STYLE CHECK')")
                await js("document.querySelector('#savePersonality').click()")
                await until("!document.querySelector('#savePersonality').disabled")
                assert await js("fetch('/api/conversation/personality').then(r=>r.json()).then(s=>s.personality===s.default_personality)")
                for width,label in ((1280,'desktop'),(390,'mobile')):
                    await cdp('Emulation.setDeviceMetricsOverride',dict(width=width,height=1000,deviceScaleFactor=1,mobile=width<500))
                    await js('window.scrollTo(0,0)')
                    assert await js('document.documentElement.scrollWidth<=window.innerWidth')
                    shot=await cdp('Page.captureScreenshot',{'format':'png'})
                    (artifacts/('models-'+label+'.png')).write_bytes(base64.b64decode(shot['data']))
                    await js("document.querySelector('#personality').scrollIntoView({block:'center'})")
                    shot=await cdp('Page.captureScreenshot',{'format':'png'})
                    (artifacts/('personality-'+label+'.png')).write_bytes(base64.b64decode(shot['data']))
                assert not errors, errors
                print('PASS: phone routing, read-only discovery, offline preservation, stale-result rejection, personality save/reload/reset, unsaved preview guard, model prompt, provider label, desktop/mobile layout')
        finally:
            if chrome:
                chrome.terminate();chrome.wait(timeout=10)
            server.terminate();server.wait(timeout=10)


if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--serve':
        serve(int(sys.argv[2]))
    else:
        asyncio.run(check())
