"""Exercise dashboard touchscreen pairing against an isolated fake head-end."""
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
    artifacts = ROOT/'artifacts'/'touchscreen-pairing'
    artifacts.mkdir(parents=True, exist_ok=True)
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    with tempfile.TemporaryDirectory(prefix='adam-pair-browser-') as profile, (artifacts/'browser.log').open('w') as log:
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
                await cdp('Page.navigate',{'url':base})
                await until("document.querySelector('#dashboard')?.hidden===false && document.querySelector('#touchPairUrl').value!==''")
                await js("document.querySelector('#touchPairForm').closest('details').open=true;document.querySelector('#touchPairName').value='Test speaker';document.querySelector('#touchPairForm').requestSubmit()")
                await until("document.querySelector('#touchPairCode').textContent.startsWith('Code: ')")
                code=await js("document.querySelector('#touchPairCode').textContent.replace(/[^0-9]/g,'')")
                assert len(code)==8
                assert await js("document.querySelector('#touchPairAddress').textContent.includes('192.168.1.50')")
                await cdp('Emulation.setDeviceMetricsOverride',dict(width=390,height=844,deviceScaleFactor=1,mobile=True))
                await js("document.querySelector('#touchPairForm').scrollIntoView({block:'start'})")
                assert await js('document.documentElement.scrollWidth<=window.innerWidth')
                shot=await cdp('Page.captureScreenshot',{'format':'png'})
                (artifacts/'dashboard-mobile.png').write_bytes(base64.b64decode(shot['data']))
                await js("document.querySelector('#touchPairCancel').click()")
                await until("document.querySelector('#touchPairResult').hidden")
                assert httpx.post(base+'/api/pairing/claim',json={'code':code,'claim_id':'a'*32}).status_code==400
                await js("document.querySelector('#touchPairForm').requestSubmit()")
                await until("document.querySelector('#touchPairCode').textContent.startsWith('Code: ')")
                code=await js("document.querySelector('#touchPairCode').textContent.replace(/[^0-9]/g,'')")
                assert httpx.post(base+'/api/pairing/claim',json={'code':code,'claim_id':'a'*32}).status_code==200
                await until("document.querySelector('#touchPairStatus').textContent.startsWith('Credentials issued')")
                assert await js("document.querySelector('#touchPairCode').textContent===''")
                await until("document.querySelector('#units').textContent.includes('Test speaker')")
                await js("document.querySelector('#touchPairForm').requestSubmit()")
                await until("document.querySelector('#touchPairCode').textContent.startsWith('Code: ')")
                await js("document.querySelector('#logout').click()")
                await until("document.querySelector('#dashboard').hidden && document.querySelector('#touchPairCode').textContent===''")
                assert not errors, errors
                print('PASS: create, cancel, claim, mobile layout, logout cleanup; no browser exceptions')
        finally:
            if chrome:
                chrome.terminate();chrome.wait(timeout=10)
            server.terminate();server.wait(timeout=10)


if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--serve':
        serve(int(sys.argv[2]))
    else:
        asyncio.run(check())
