"""Exercise the shipped WASM worker in Chrome with silence and private WAV files.

Pass one or more --positive WAV paths. Audio stays local and is never committed.
No ADAM server, real Home Assistant action, or transcription service is involved.
"""
import argparse
import asyncio
import base64
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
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
from headend.clips import parse_wav
from tools.check_accounts_browser import free_port


async def check(positives, scalar=False, *, web_root=None):
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *_): pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, directory=str(web_root or ROOT/'headend/web/dist')))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    debug = free_port()
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    page_url = f'http://127.0.0.1:{server.server_port}/wake/LICENSES.txt'
    with tempfile.TemporaryDirectory(prefix='adam-wake-check-', ignore_cleanup_errors=True) as scratch:
        with open(Path(scratch)/'chrome.log', 'w') as log:
            chrome = subprocess.Popen([os.environ.get('CHROME_BIN',r'C:\Program Files\Google\Chrome\Application\chrome.exe'),
                '--headless=new','--no-sandbox',*(['--js-flags=--no-wasm-simd'] if scalar else []),f'--remote-debugging-port={debug}',f'--user-data-dir={scratch}/profile',
                page_url],stdout=log,stderr=log,creationflags=flags)
            try:
                for _ in range(100):
                    try:
                        pages = httpx.get(f'http://127.0.0.1:{debug}/json',timeout=1).json()
                        target = next(t for t in pages if t['type']=='page' and t['url']==page_url)
                        break
                    except (httpx.HTTPError, StopIteration): await asyncio.sleep(.1)
                else:
                    raise RuntimeError('The wake test page did not open')
                seq=0
                async with websockets.connect(target['webSocketDebuggerUrl'],max_size=8*1024*1024) as ws:
                    async def js(expression):
                        nonlocal seq
                        seq+=1
                        await ws.send(json.dumps(dict(id=seq,method='Runtime.evaluate',params=dict(expression=expression,awaitPromise=True,returnByValue=True))))
                        while True:
                            result=json.loads(await ws.recv())
                            if result.get('id')==seq:
                                value=result['result']
                                if 'exceptionDetails' in value: raise AssertionError(value)
                                return value.get('result',{}).get('value')
                    # Chrome can expose a target while the execution context still belongs to about:blank.
                    for _ in range(100):
                        if await js("location.href === "+json.dumps(page_url)+" && document.readyState === 'complete'"):
                            break
                        await asyncio.sleep(.1)
                    else:
                        raise RuntimeError('The wake test page did not finish loading')
                    await js("""window.worker = new Worker('/wake/worker.js');
                    window.resetWorker = () => {worker.terminate();worker=new Worker('/wake/worker.js');return send({type:'init'})};
                    window.send = data => new Promise((resolve,reject)=>{
                      const timer=setTimeout(()=>reject(Error('Worker timeout')),30000);
                      worker.onmessage=e=>{clearTimeout(timer);e.data.type==='error'?reject(Error(e.data.message)):resolve(e.data)};
                      worker.onerror=e=>{clearTimeout(timer);reject(Error(e.message))};worker.postMessage(data);
                    }); send({type:'init'});""")
                    async def feed(samples):
                        raw=base64.b64encode(np.asarray(samples,dtype='<i2').tobytes()).decode()
                        return await js("""(async()=>{
                          const bytes=Uint8Array.from(atob("""+json.dumps(raw)+"""),c=>c.charCodeAt(0)),pcm=new Int16Array(bytes.buffer);
                          let max=0,ms=0,featureMax=0,inferences=0;
                          for(let i=0;i<pcm.length;i+=320){const r=await send({type:'audio',pcm:pcm.slice(i,i+320)});max=Math.max(max,r.probability);featureMax=Math.max(featureMax,r.featureMax);inferences+=r.inferences;ms+=r.milliseconds;if(r.detected)return {detected:true,max,ms,featureMax,inferences,samples:i+320};}
                          return {detected:false,max,ms,featureMax,inferences,samples:pcm.length};
                        })()""")
                    silence=await feed(np.zeros(160000,dtype='<i2')); assert not silence['detected'],silence
                    tone=await feed((4000*np.sin(np.arange(80000)*2*np.pi*440/16000)).astype('<i2')); assert not tone['detected'],tone
                    results=[]
                    for filename in positives:
                        rate,pcm=parse_wav(Path(filename).read_bytes()); assert rate==16000
                        await js("resetWorker()")
                        result=await feed(np.concatenate([np.zeros(16000,dtype='<i2'),pcm[:,0],np.zeros(16000,dtype='<i2')]))
                        results.append(result)
                        print(json.dumps(dict(clip=len(results),**result)),flush=True)
                    assert not positives or all(r['detected'] for r in results),results
                    # Verify reset clears resource variables and previous detection.
                    await js("resetWorker()")
                    assert not (await feed(np.zeros(80000,dtype='<i2')))['detected']
                    await js('worker.terminate()')
                    print(json.dumps(dict(silence=silence,tone=tone,positive_count=len(results),reset=True)))
                    await ws.send(json.dumps(dict(id=seq+1,method='Browser.close')))
                    await asyncio.to_thread(chrome.wait, timeout=10)
            finally:
                if chrome.poll() is None:
                    chrome.terminate()
                    chrome.wait(timeout=10)
                server.shutdown()
                server.server_close()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--positive',action='append',default=[])
    parser.add_argument('--scalar',action='store_true',help='Disable SIMD to exercise the fallback WASM asset')
    args=parser.parse_args();asyncio.run(check(args.positive,args.scalar))
