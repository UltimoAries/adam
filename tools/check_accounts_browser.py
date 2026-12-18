"""Family account flows in an isolated browser with synthetic HA devices."""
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
    artifacts = ROOT / 'artifacts' / 'accounts'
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
                seq, errors = 0, []

                async def cdp(method, params=None):
                    nonlocal seq
                    seq += 1
                    current = seq
                    await ws.send(json.dumps(dict(id=current, method=method, params=params or {})))
                    while True:
                        reply = json.loads(await ws.recv())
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
                await cdp('Emulation.setDeviceMetricsOverride', dict(width=1280, height=1000, deviceScaleFactor=1, mobile=False))
                await until("document.querySelector('#loginForm') !== null")
                async def navigate(path):
                    await cdp('Page.navigate', {'url':base+path})
                    await until("location.pathname==="+json.dumps(path)+" && document.readyState==='complete'")
                async def fill(fields):
                    for key,value in fields.items():
                        await js("document.getElementById("+json.dumps(key)+").value="+json.dumps(value))
                async def submit(form):
                    await js("document.getElementById("+json.dumps(form)+").requestSubmit()")
                async def login(name,password,destination):
                    await js("fetch('/api/auth/logout',{method:'POST'})")
                    await navigate('/')
                    await until("!!document.querySelector('#login') && !document.querySelector('#login').disabled")
                    await fill({'username':name,'password':password});await submit('loginForm')
                    await until("location.pathname==="+json.dumps(destination)+" && document.readyState==='complete'")
                await login('admin','test-only-password-123','/')
                await until("!document.querySelector('#dashboard').hidden")
                await navigate('/users');await until("document.querySelectorAll('.user-row').length===1")
                for name,role in [('familycontroller','controller'),('familyviewer','viewer')]:
                    await fill({'createUsername':name,'createPassword':'temporary-family-pass-123','createRole':role})
                    await submit('createForm')
                    await until("document.querySelector('#notice').textContent.includes('Account created for "+name+"') && !document.querySelector('#createForm button').disabled")
                assert await js("document.querySelectorAll('.user-row').length") == 3
                await js("document.querySelector('#editStaySignedIn').click()")
                await submit('editForm')
                await until("document.querySelector('#notice').textContent==='Account saved.' && !document.querySelector('#editForm button').disabled")
                await navigate('/users')
                await until("document.querySelectorAll('.user-row').length===3")
                await js("document.querySelector('[data-user-id=\"3\"]').click()")
                await until("document.querySelector('#editStaySignedIn').checked && !document.querySelector('#editForm button').disabled")
                await screenshot('users-desktop.png')
                await cdp('Emulation.setDeviceMetricsOverride', dict(width=390,height=844,deviceScaleFactor=1,mobile=True))
                assert await js('document.documentElement.scrollWidth<=innerWidth')
                await screenshot('users-mobile.png')
                # Place a synthetic light as administrator; no real home devices are accessed.
                await js("fetch('/api/map/lights').then(r=>r.json()).then(d=>fetch('/api/map/lights/light.lounge',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({room_id:'living',version:d.version})}))")
                for name in ('familycontroller','familyviewer'):
                    await login(name,'temporary-family-pass-123','/account')
                    await until("document.querySelector('#passwordHelp')?.textContent.includes('temporary password')")
                    assert await js("fetch('/api/map/lights').then(r=>r.status)") == 403
                    await fill({'currentPassword':'temporary-family-pass-123','newPassword':'personal-family-pass-456','confirmPassword':'does-not-match-123'})
                    await submit('passwordForm');await until("document.querySelector('#notice').textContent.includes('do not match')")
                    await fill({'confirmPassword':'personal-family-pass-456'});await submit('passwordForm')
                    await until("location.pathname==='/' && !!document.querySelector('#loginForm')")
                    await login(name,'personal-family-pass-456','/devices')
                    await until("document.querySelectorAll('.device-card').length>0")
                    await until("document.querySelectorAll('.adam-nav-links a:not([hidden])').length===3")
                    assert await js('document.documentElement.scrollWidth<=innerWidth')
                    assert await js("fetch('/api/users').then(r=>r.status)") == 403
                    if name=='familycontroller':
                        await until("!!document.querySelector('.device-card[data-entity=\"light.lounge\"] button:not(:disabled)')")
                        await js("document.querySelector('.device-card[data-entity=\"light.lounge\"] button').click()")
                        await until("document.querySelector('#notice').textContent.includes('now on')")
                        await screenshot('controller-mobile.png')
                    else:
                        assert await js("document.querySelectorAll('.device-card button').length") == 0
                        await screenshot('viewer-mobile.png')
                    await navigate('/map');await until("document.querySelectorAll('.light-marker').length===1")
                    assert await js("document.querySelector('#moveMode').hidden")
                    if name=='familyviewer':
                        assert await js("document.querySelector('#mapHelp').textContent.includes('View-only')")
                        await js("document.querySelector('.light-marker').click()")
                        assert await js("fetch('/api/family/devices/light.lounge/actions',{method:'POST',headers:{'Content-Type':'application/json'},body:'{\"action\":\"off\"}'}).then(r=>r.status)") == 403
                    await navigate('/account');await until("document.querySelectorAll('#ownSessions .session-row').length===1")
                    assert await js("document.querySelector('#adminPanel').hidden")
                await login('admin','test-only-password-123','/')
                await until("!document.querySelector('#dashboard').hidden")
                await navigate('/users');await until("document.querySelectorAll('.user-row').length===3")
                with httpx.Client(base_url=base,trust_env=False) as other:
                    assert other.post('/api/auth/login',json=dict(username='familycontroller',password='personal-family-pass-456')).status_code==200
                await js("[...document.querySelectorAll('.user-row')].find(r=>r.textContent.includes('familycontroller')).querySelector('button').click()")
                await until("document.querySelectorAll('#memberSessions .session-row').length===1 && !document.querySelector('#memberSessions button').disabled")
                await js("document.querySelector('#memberSessions button').click()")
                await until("document.querySelector('#memberSessions').textContent.includes('No active sessions')")
                # The one device command came from the controller; viewer clicks did nothing.
                actions=await js("fetch('/api/fixture/map-state',{method:'PUT',headers:{'Content-Type':'application/json'},body:'{}'}).then(r=>r.json()).then(r=>r.actions)")
                assert len(actions)==1,actions
                assert not errors,errors
                print(json.dumps(dict(create_accounts=True,temporary_password_flow=True,controller=True,viewer=True,session_revocation=True,mobile=True,device_actions=len(actions),javascript_errors=0)))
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
