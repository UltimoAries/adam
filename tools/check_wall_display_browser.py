"""Wall display idle, touch, permissions and reconnect checks with synthetic devices."""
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
import time

import httpx
import websockets

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def serve(port):
    import uvicorn
    from fastapi import Request
    from headend.test_map_lights import MapLightTests
    fixture = MapLightTests()
    fixture.setUp()
    if os.environ.get('ADAM_MAP_PREVIEW_DIRECTORY'):
        from headend.map_layout import load_private_layout
        source = Path(os.environ['ADAM_MAP_PREVIEW_DIRECTORY'])
        layout = load_private_layout(source)
        if layout is None:
            raise ValueError('The private preview directory has no map layout.')
        destination = fixture.app.state.auth.directory / 'maps'
        destination.mkdir()
        shutil.copy2(source / 'maps/layout.json', destination / 'layout.json')
        shutil.copy2(layout['image'], destination / layout['image'].name)
        fixture.map.__init__(fixture.app.state.auth, fixture.service)
    if os.environ.get('ADAM_MAP_LAMP_CHECK'):
        fixture.rows.extend([
            dict(entity_id='light.lamp_one', state='on', attributes=dict(friendly_name='Bedside Lamp 1', brightness=255, supported_color_modes=['brightness'])),
            dict(entity_id='light.lamp_two', state='on', attributes=dict(friendly_name='Bedside lamp 2', brightness=128, supported_color_modes=['brightness'])),
        ])
        fixture.refresh()
    fixture.map.clock = time.monotonic

    @fixture.app.put('/api/fixture/map-state')
    async def change(request: Request):
        options = await request.json()
        with fixture.map.lock:
            for row in fixture.rows:
                if row['entity_id'] in options:
                    row['state'] = options[row['entity_id']]
                if row['entity_id'] in options.get('brightness', {}):
                    row['attributes']['brightness'] = options['brightness'][row['entity_id']]
            fixture.map.cached = None
        return {'actions': fixture.actions}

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
    chrome_path = os.environ.get('CHROME_BIN') or shutil.which('chromium') or shutil.which('google-chrome') or r'C:\Program Files\Google\Chrome\Application\chrome.exe'
    artifacts = ROOT / 'artifacts' / 'wall-display'
    artifacts.mkdir(parents=True, exist_ok=True)
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    with tempfile.TemporaryDirectory(prefix='adam-map-browser-') as profile, (artifacts / 'browser.log').open('w') as log:
        server = subprocess.Popen([sys.executable, __file__, '--serve', str(port)], cwd=ROOT, stdout=log, stderr=log, creationflags=flags)
        chrome = None
        try:
            for _ in range(100):
                try:
                    if httpx.get(base+'/api/health', timeout=.5).is_success:
                        break
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(.2)
            else:
                raise RuntimeError('Fixture failed to start; see '+str(artifacts / 'browser.log'))
            chrome = subprocess.Popen([chrome_path, '--headless=new', '--no-sandbox', '--enable-unsafe-swiftshader',
                '--use-angle=swiftshader', '--remote-debugging-port='+str(debug), '--user-data-dir='+profile,
                '--no-first-run', base], stdout=log, stderr=log, creationflags=flags)
            for _ in range(100):
                try:
                    target = next(t for t in httpx.get(f'http://127.0.0.1:{debug}/json', timeout=.5).json()
                                  if t['type'] == 'page' and str(port) in t['url'])
                    break
                except (httpx.HTTPError, StopIteration):
                    pass
                await asyncio.sleep(.2)
            else:
                raise RuntimeError('Chrome failed to start')
            async with websockets.connect(target['webSocketDebuggerUrl'], max_size=8*1024*1024) as ws:
                seq, errors, map_reads = 0, [], 0

                async def cdp(method, params=None):
                    nonlocal seq, map_reads
                    seq += 1
                    current = seq
                    await ws.send(json.dumps(dict(id=current, method=method, params=params or {})))
                    while True:
                        reply = json.loads(await ws.recv())
                        if reply.get('method') == 'Network.requestWillBeSent' and reply['params']['request']['url'] == base+'/api/map/lights':
                            map_reads += 1
                        if reply.get('method') == 'Runtime.exceptionThrown':
                            errors.append(reply)
                        if reply.get('id') == current:
                            if 'error' in reply:
                                raise RuntimeError(reply)
                            return reply.get('result', {})

                async def js(expression):
                    result = await cdp('Runtime.evaluate', dict(expression=expression, awaitPromise=True, returnByValue=True))
                    if 'exceptionDetails' in result:
                        raise RuntimeError(result)
                    return result.get('result', {}).get('value')

                async def until(expression):
                    for _ in range(180):
                        if await js(expression):
                            return
                        await asyncio.sleep(.1)
                    detail = await js("({accountNotice:document.querySelector('#notice')?.textContent, active:document.activeElement?.outerHTML, notice:document.querySelector('#mapNotice')?.textContent, result:document.querySelector('#controlResult')?.textContent, mode:document.querySelector('#moveMode')?.outerHTML})")
                    raise AssertionError((expression, detail, errors))

                async def screenshot(name):
                    result = await cdp('Page.captureScreenshot', {'format': 'png'})
                    (artifacts / name).write_bytes(base64.b64decode(result['data']))

                await cdp('Runtime.enable')
                await cdp('Network.enable')
                await cdp('Emulation.setDeviceMetricsOverride',dict(width=1080,height=810,deviceScaleFactor=1,mobile=True))
                await cdp('Emulation.setTouchEmulationEnabled',{'enabled':True,'maxTouchPoints':5})
                with httpx.Client(base_url=base,trust_env=False) as admin:
                    assert admin.post('/api/auth/login',json=dict(username='admin',password='test-only-password-123')).status_code==200
                    view=admin.get('/api/map/lights').json()
                    assert admin.put('/api/map/lights/light.lounge',json=dict(room_id='living',version=view['version'])).status_code==200
                    def actions():return admin.put('/api/fixture/map-state',json={}).json()['actions']
                    async def touch(x,y):
                        await cdp('Input.dispatchTouchEvent',{'type':'touchStart','touchPoints':[{'x':x,'y':y}]})
                        await cdp('Input.dispatchTouchEvent',{'type':'touchEnd','touchPoints':[]})
                    async def marker_point():
                        return await js("(()=>{const r=document.querySelector('.light-marker').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()")
                    await cdp('Page.navigate',{'url':base+'/map?wall=1'})
                    await until("!!document.querySelector('#signIn') && !document.querySelector('#signIn').hidden")
                    assert await js("document.querySelector('#signIn a').getAttribute('href')")=='/?next=%2Fmap%3Fwall%3D1'
                    await cdp('Page.navigate',{'url':base+'/?next=%2Fmap%3Fwall%3D1'})
                    await until("document.readyState==='complete' && typeof document.querySelector('#loginForm')?.onsubmit==='function' && !document.querySelector('#login').disabled")
                    await js("document.querySelector('#username').value='admin';document.querySelector('#password').value='test-only-password-123';document.querySelector('#loginForm').requestSubmit()")
                    await until("location.pathname==='/map' && !document.querySelector('#wallSetup')?.hidden && !!document.querySelector('.light-marker')")
                    await js("document.querySelector('#enableWall').click()")
                    await until("document.body.classList.contains('wall-display') && document.querySelector('#moveMode').hidden")
                    assert await js("fetch('/api/users').then(r=>r.status)")==403
                    assert await js("fetch('/api/account').then(r=>r.status)")==403
                    assert await js('document.documentElement.scrollWidth<=innerWidth')
                    assert await js("document.querySelector('#floorSurface').getBoundingClientRect().bottom<=innerHeight")
                    await screenshot('ipad-landscape.png')
                    idle_started=time.monotonic()
                    print('Checking the real 150-second idle timer...',flush=True)
                    for _ in range(330):
                        if await js("!document.querySelector('#wallSleep').hidden && getComputedStyle(document.querySelector('#wallSleep')).opacity==='1'"):break
                        await asyncio.sleep(.5)
                    else:raise AssertionError('Wall display did not go dark after 150 seconds')
                    elapsed=time.monotonic()-idle_started
                    assert 145<=elapsed<=160,elapsed
                    await screenshot('ipad-dark.png')
                    reads_before=map_reads
                    await asyncio.sleep(6)
                    await js('true')
                    assert map_reads==reads_before,(map_reads,reads_before)
                    point=await marker_point();await touch(point['x'],point['y'])
                    await until("document.querySelector('#wallSleep').hidden && document.querySelector('.light-marker').dataset.state==='off'")
                    await asyncio.sleep(.8)
                    assert actions()==[],actions()
                    assert map_reads>reads_before
                    point=await marker_point();await touch(point['x'],point['y'])
                    await until("document.querySelector('.light-marker').dataset.state==='on'")
                    assert len(actions())==1
                    # Wake while offline: stale device states must not remain actionable.
                    await js("document.querySelector('#darkenWall').click()")
                    await until("!document.querySelector('#wallSleep').hidden")
                    await cdp('Network.setBlockedURLs',{'urls':[base+'/api/map/lights']})
                    await touch(100,100)
                    await until("document.querySelector('#wallSleep').hidden && document.querySelector('.light-marker').dataset.state==='unavailable'")
                    await asyncio.sleep(.8)
                    point=await marker_point();await touch(point['x'],point['y']);assert len(actions())==1
                    await cdp('Network.setBlockedURLs',{'urls':[]})
                    await until("document.querySelector('.light-marker').dataset.state==='on'")
                    await cdp('Emulation.setDeviceMetricsOverride',dict(width=810,height=1080,deviceScaleFactor=1,mobile=True))
                    assert await js('document.documentElement.scrollWidth<=innerWidth')
                    await screenshot('ipad-portrait.png')
                    await cdp('Page.reload')
                    await until("document.body.classList.contains('wall-display') && !!document.querySelector('.light-marker')")
                    sessions=admin.get('/api/users/1/sessions').json()['sessions']
                    wall=next(s for s in sessions if s['wall_display'])
                    assert admin.delete('/api/users/1/sessions/'+wall['id']).status_code==200
                    await until("!document.querySelector('#signIn').hidden && document.querySelectorAll('.light-marker').length===0")
                    assert not await js("document.querySelector('#floorArtwork').hasAttribute('src')")
                    assert admin.get('/api/users').status_code==200
                    assert not errors,errors
                    print(json.dumps(dict(wall_session=True,ipad_landscape=True,ipad_portrait=True,idle_seconds=round(elapsed,1),sleep_stops_map_polling=True,wake_does_not_toggle=True,control_after_wake=True,offline_recovery=True,persistent_reload=True,revocation=True,device_actions=len(actions()),javascript_errors=0)))
        finally:
            if chrome:
                if os.name == 'nt':
                    subprocess.run(['taskkill','/PID',str(chrome.pid),'/T','/F'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
                else:
                    chrome.terminate()
                chrome.wait(timeout=10)
            server.terminate(); server.wait(timeout=10)


if __name__ == '__main__':
    if '--serve' in sys.argv:
        serve(int(sys.argv[-1]))
    else:
        asyncio.run(check())
