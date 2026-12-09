"""Isolated room-placement/browser checks. Uses synthetic HA; never opens real devices."""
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
    artifacts = ROOT / 'artifacts' / ('map-maker' if os.environ.get('ADAM_MAP_MAKER_CHECK') else 'map-lights')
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
                    detail = await js("({active:document.activeElement?.outerHTML, notice:document.querySelector('#mapNotice')?.textContent, result:document.querySelector('#controlResult')?.textContent, mode:document.querySelector('#moveMode')?.outerHTML})")
                    raise AssertionError((expression, detail, errors))

                async def screenshot(name):
                    result = await cdp('Page.captureScreenshot', {'format': 'png'})
                    (artifacts / name).write_bytes(base64.b64decode(result['data']))

                await cdp('Runtime.enable')
                await cdp('Emulation.setDeviceMetricsOverride', dict(width=1280, height=1100, deviceScaleFactor=1, mobile=False))
                await until("location.origin==="+json.dumps(base)+" && document.readyState==='complete'")
                await js("fetch('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:'admin',password:'test-only-password-123'})}).then(r=>r.json())")
                await cdp('Page.navigate', {'url': base+'/map'})
                await until("document.querySelector('#lightChoice')?.options.length==="+str(5 if os.environ.get('ADAM_MAP_LAMP_CHECK') else 3))
                async def actions():
                    return await js("fetch('/api/fixture/map-state',{method:'PUT',headers:{'Content-Type':'application/json'},body:'{}'}).then(r=>r.json()).then(r=>r.actions)")
                if os.environ.get('ADAM_MAP_MAKER_CHECK'):
                    from check_map_maker_browser import check_maker
                    await check_maker(js, cdp, until, screenshot, actions)
                    assert not errors, errors
                    return
                if os.environ.get('ADAM_MAP_LAMP_CHECK'):
                    async def fixture(values):
                        await js("fetch('/api/fixture/map-state',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify("+json.dumps(values)+")}).then(r=>r.json())")
                    async def device(entity):
                        return await js("fetch('/api/map/lights').then(r=>r.json()).then(s=>s.devices.find(d=>d.entity_id==="+json.dumps(entity)+"))")
                    def glow(entity):
                        return "document.querySelector('.lamp-illumination[data-entity=\""+entity+"\"]')"
                    def marker(entity):
                        return "document.querySelector('.light-marker[data-entity=\""+entity+"\"]')"
                    await js("document.querySelector('#moveMode').click()")
                    for entity in ('light.bedroom','light.lamp_one','light.lamp_two'):
                        await js("document.querySelector('#lightChoice').value="+json.dumps(entity)+";document.querySelector('#lightChoice').dispatchEvent(new Event('change'));document.querySelector('#roomChoice').value='bedroom';document.querySelector('#roomChoice').dispatchEvent(new Event('change'));document.querySelector('#placeLight').click()")
                        await until(marker(entity)+" && !document.querySelector('#moveMode').disabled")
                    assert await actions() == []
                    await until("document.querySelectorAll('.lamp-illumination').length===2")
                    first,second=await device('light.lamp_one'),await device('light.lamp_two')
                    assert (first['x'],first['y']) != (second['x'],second['y'])
                    for entity in ('light.lamp_one','light.lamp_two'):
                        lamp=await device(entity)
                        assert await js("Number("+glow(entity)+".getAttribute('cx'))") == lamp['x']
                        assert await js("Number("+glow(entity)+".getAttribute('cy'))") == lamp['y']
                        assert await js(glow(entity)+".getAttribute('clip-path')") == 'url(#roomClip-bedroom)'
                        assert await js("getComputedStyle("+glow(entity)+").pointerEvents") == 'none'
                    assert await js("document.querySelector('[data-room=bedroom]').dataset.state") == 'on'
                    assert await js("document.querySelector('[data-room=bedroom]').dataset.illumination") == 'off'
                    assert await js("getComputedStyle(document.querySelector('[data-room=bedroom] .room-illumination')).opacity") == '0'
                    assert await js("Number("+glow('light.lamp_one')+".style.opacity)>Number("+glow('light.lamp_two')+".style.opacity)")
                    ratio=await js("(()=>{const e="+glow('light.lamp_one')+",r=document.querySelector('#floorSvg').getBoundingClientRect(),v=document.querySelector('#floorSvg').viewBox.baseVal;return (e.rx.baseVal.value*r.width/v.width)/(e.ry.baseVal.value*r.height/v.height)})()")
                    assert abs(ratio-1)<.01,ratio
                    await js("document.querySelector('#floorSurface').scrollIntoView({block:'center'})")
                    await screenshot('lamps-independent.png')
                    # The light pool follows a drag immediately, before saving it.
                    source=await js("(()=>{const r="+marker('light.lamp_one')+".getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()")
                    await cdp('Input.dispatchMouseEvent',dict(type='mousePressed',button='left',buttons=1,clickCount=1,**source))
                    await cdp('Input.dispatchMouseEvent',dict(type='mouseMoved',button='left',buttons=1,x=source['x']+12,y=source['y']+4))
                    assert await js("Number("+glow('light.lamp_one')+".getAttribute('cx'))") != first['x']
                    await cdp('Input.dispatchMouseEvent',dict(type='mouseReleased',button='left',buttons=0,x=source['x']+12,y=source['y']+4))
                    await until("!document.querySelector('#moveMode').disabled")
                    moved=await device('light.lamp_one');assert moved['x']>first['x']
                    await cdp('Page.reload')
                    await until(glow('light.lamp_one')+" && Number("+glow('light.lamp_one')+".getAttribute('cx'))==="+str(moved['x']))
                    # Regular lights still light the room independently of lamps.
                    await fixture({'light.bedroom':'on'})
                    await until("document.querySelector('[data-room=bedroom]').dataset.illumination==='on'")
                    regular=await device('light.bedroom')
                    assert await js("Number(document.querySelector('#roomGlow-bedroom').getAttribute('cx'))") == regular['x']
                    await fixture({'light.bedroom':'off','brightness':{'light.lamp_one':32,'light.lamp_two':0}})
                    await until("Number("+glow('light.lamp_one')+".style.opacity)<.2 && Number("+glow('light.lamp_two')+".style.opacity)===0")
                    await fixture({'light.lamp_one':'unavailable'})
                    await until("Number("+glow('light.lamp_one')+".style.opacity)===0")
                    # A read failure must not leave stale lamp or room glow behind.
                    await fixture({'light.lamp_one':'on','brightness':{'light.lamp_one':255}})
                    await until("Number("+glow('light.lamp_one')+".style.opacity)>.8")
                    await js("window.savedFetch=window.fetch;window.fetch=(p,o)=>String(p)==='/api/map/lights'?Promise.reject(Error('fixture outage')):window.savedFetch(p,o)")
                    await until("Number("+glow('light.lamp_one')+".style.opacity)===0")
                    await js("window.fetch=window.savedFetch")
                    await until("Number("+glow('light.lamp_one')+".style.opacity)>.8")
                    # Renaming changes illumination style without moving the marker.
                    await js("fetch('/api/home-assistant/inventory/light.lamp_one',{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:'Bedside Light',aliases:['Lamp']})}).then(r=>r.json())")
                    await until("!"+glow('light.lamp_one'))
                    renamed=await device('light.lamp_one');assert (renamed['x'],renamed['y'])==(moved['x'],moved['y'])
                    assert not renamed['is_lamp']
                    await js("fetch('/api/home-assistant/inventory/light.lamp_one',{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:'Bedside Lamp 1'})}).then(r=>r.json())")
                    await fixture({'light.lamp_two':'on','brightness':{'light.lamp_two':128}})
                    await until("document.querySelectorAll('.lamp-illumination').length===2")
                    await cdp('Emulation.setDeviceMetricsOverride',dict(width=390,height=1000,deviceScaleFactor=1,mobile=True))
                    assert await js('document.documentElement.scrollWidth<=innerWidth')
                    await screenshot('lamps-mobile.png')
                    # Removal and session expiry remove lamp overlays as well as markers.
                    await js("document.querySelector('#moveMode').click();document.querySelector('#lightChoice').value='light.lamp_two';document.querySelector('#lightChoice').dispatchEvent(new Event('change'));document.querySelector('#removeLight').click()")
                    await until("!"+glow('light.lamp_two')+" && !document.querySelector('#moveMode').disabled")
                    assert await actions() == []
                    await js("fetch('/api/auth/logout',{method:'POST'})")
                    await until("document.querySelector('#mapDashboard').hidden")
                    assert await js("document.querySelectorAll('.lamp-illumination').length") == 0
                    assert not errors,errors
                    print(json.dumps(dict(lamps=True,individual_centers=True,room_clipping=True,circular_glow=True,drag_follows=True,persistence=True,brightness=True,unavailable=True,failure_recovery=True,regular_lights_unchanged=True,renames=True,removal=True,mobile=True,device_actions=0,javascript_errors=0)))
                    return
                if os.environ.get('ADAM_MAP_PREVIEW_DIRECTORY'):
                    from check_map_artwork_browser import check_artwork
                    await check_artwork(js, cdp, until, screenshot, actions)
                    assert not errors, errors
                    return
                assert await js("document.querySelectorAll('.floor-room').length") == 8
                assert await js("document.querySelector('#moveMode').getAttribute('aria-pressed')") == 'false'
                await js("document.querySelector('#moveMode').click()")
                await js("document.querySelector('#lightChoice').value='light.lounge';document.querySelector('#lightChoice').dispatchEvent(new Event('change'));document.querySelector('#placeLight').click()")
                await until("document.querySelector('.light-marker')?.dataset.state==='off' && !document.querySelector('#moveMode').disabled")
                await screenshot('desktop-off.png')
                # Layout changes and selection must never trigger device actions.
                assert await actions() == []
                await js("document.querySelector('.light-marker').click()")
                assert await actions() == []
                assert await js("document.querySelector('#lightControls button').disabled")
                await js("document.querySelector('#moveMode').click()")
                # A drag in control mode must neither move nor toggle the marker.
                drag_start = await js("(()=>{const r=document.querySelector('.light-marker').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()")
                drag_end = dict(x=drag_start['x']+40, y=drag_start['y']+20)
                await cdp('Input.dispatchMouseEvent', dict(type='mousePressed', button='left', buttons=1, clickCount=1, **drag_start))
                await cdp('Input.dispatchMouseEvent', dict(type='mouseMoved', button='left', buttons=1, **drag_end))
                await cdp('Input.dispatchMouseEvent', dict(type='mouseReleased', button='left', buttons=0, clickCount=1, **drag_end))
                assert await actions() == []
                # A pending command must not claim on or illuminate the room.
                await js("window.normalFetch=window.fetch;window.fetch=(p,o)=>String(p).endsWith('/actions')?new Promise(resolve=>{window.releaseAction=()=>resolve(window.normalFetch(p,o))}):window.normalFetch(p,o);document.querySelector('.light-marker').click()")
                assert await js("document.querySelector('.light-marker').dataset.state") == 'off'
                assert await js("document.querySelector('#moveMode').disabled")
                assert await js("getComputedStyle(document.querySelector('[data-room=living] .room-illumination')).opacity") == '0'
                await js("window.releaseAction();window.fetch=window.normalFetch")
                await until("document.querySelector('.light-marker')?.dataset.state==='on' && !document.querySelector('#moveMode').disabled")
                assert len(await actions()) == 1
                await screenshot('desktop-on.png')
                await js("document.querySelector('.light-marker').click()")
                await until("document.querySelector('.light-marker').dataset.state==='off' && !document.querySelector('#moveMode').disabled")
                assert len(await actions()) == 2
                await js("document.querySelector('.light-marker').focus()")
                await cdp('Input.dispatchKeyEvent', dict(type='keyDown', key='Enter', code='Enter', windowsVirtualKeyCode=13, text='\r'))
                await cdp('Input.dispatchKeyEvent', dict(type='keyUp', key='Enter', code='Enter', windowsVirtualKeyCode=13))
                await until("document.querySelector('.light-marker').dataset.state==='on' && !document.querySelector('#moveMode').disabled")
                assert len(await actions()) == 3
                # In view mode the inspector is hidden and room clicks do nothing.
                assert await js("document.querySelector('#lightInspector').hidden")
                await js("document.querySelector('[data-room=kitchen]').dispatchEvent(new MouseEvent('click',{bubbles:true}))")
                assert len(await actions()) == 3
                assert await js("document.querySelector('#roomChoice').value") == 'living'
                await js("window.savedFetch=window.fetch;window.fetch=(p,o)=>String(p)==='/api/map/lights'?Promise.reject(Error('test outage')):window.savedFetch(p,o)")
                await until("document.querySelector('.light-marker')?.dataset.state==='unavailable'")
                assert await js("document.querySelectorAll('#lightControls button').length") == 0
                await js("document.querySelector('.light-marker').click()")
                assert len(await actions()) == 3
                await until("getComputedStyle(document.querySelector('[data-room=living] .room-illumination')).opacity==='0'")
                await js("window.fetch=window.savedFetch")
                await until("document.querySelector('.light-marker')?.dataset.state==='on'")
                # Native pointer drag into the kitchen persists normalized coordinates.
                await js("document.querySelector('#moveMode').click();document.querySelector('#floorSurface').scrollIntoView({block:'center'})")
                source = await js("(()=>{const r=document.querySelector('.light-marker').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()")
                dest = await js("(()=>{const r=document.querySelector('#floorSurface').getBoundingClientRect();return {x:r.x+r.width*.56,y:r.y+r.height*.30}})()")
                await cdp('Input.dispatchMouseEvent', dict(type='mouseMoved', **source))
                await cdp('Input.dispatchMouseEvent', dict(type='mousePressed', button='left', buttons=1, clickCount=1, **source))
                for step in range(1, 9):
                    pos = {k: source[k]+(dest[k]-source[k])*step/8 for k in ('x','y')}
                    await cdp('Input.dispatchMouseEvent', dict(type='mouseMoved', button='left', buttons=1, **pos))
                await cdp('Input.dispatchMouseEvent', dict(type='mouseReleased', button='left', buttons=0, clickCount=1, **dest))
                await until("document.querySelector('#roomChoice').value==='kitchen' && !document.querySelector('#moveMode').disabled")
                saved = await js("fetch('/api/map/lights').then(r=>r.json()).then(r=>r.devices.find(d=>d.entity_id==='light.lounge'))")
                assert saved['room_id'] == 'kitchen', saved
                assert abs(saved['x']-560) < 3 and abs(saved['y']-210) < 3, saved
                assert len(await actions()) == 3
                # Focused markers support keyboard positioning without switching power.
                await js("document.querySelector('.light-marker').focus()")
                await cdp('Input.dispatchKeyEvent', dict(type='keyDown', key='ArrowRight', code='ArrowRight', windowsVirtualKeyCode=39))
                await cdp('Input.dispatchKeyEvent', dict(type='keyUp', key='ArrowRight', code='ArrowRight', windowsVirtualKeyCode=39))
                await until("!document.querySelector('#moveMode').disabled")
                moved = await js("fetch('/api/map/lights').then(r=>r.json()).then(r=>r.devices.find(d=>d.entity_id==='light.lounge'))")
                assert moved['x'] == saved['x']+10, moved
                await js('window.browserCheckReload=true')
                await cdp('Page.reload')
                await until("!window.browserCheckReload && document.querySelector('.light-marker')?.dataset.state==='on'")
                persisted = await js("document.querySelector('.light-marker').style.left")
                assert abs(float(persisted.rstrip('%'))-moved['x']/10) < .01
                # Touch dragging and responsive sidebar on a narrow screen.
                await cdp('Emulation.setDeviceMetricsOverride', dict(width=390, height=1000, deviceScaleFactor=1, mobile=True))
                await cdp('Emulation.setTouchEmulationEnabled', {'enabled': True})
                await js("document.querySelector('#moveMode').click();document.querySelector('#floorSurface').scrollIntoView({block:'center'})")
                source = await js("(()=>{const r=document.querySelector('.light-marker').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()")
                dest = dict(x=source['x']-30, y=source['y']+20)
                await cdp('Input.dispatchTouchEvent', {'type':'touchStart','touchPoints':[source]})
                await cdp('Input.dispatchTouchEvent', {'type':'touchMove','touchPoints':[dest]})
                await cdp('Input.dispatchTouchEvent', {'type':'touchEnd','touchPoints':[]})
                await until("!document.querySelector('#moveMode').disabled")
                touched = await js("fetch('/api/map/lights').then(r=>r.json()).then(r=>r.devices.find(d=>d.entity_id==='light.lounge'))")
                assert touched['x'] < moved['x']-10, touched
                assert await js('document.documentElement.scrollWidth<=window.innerWidth'), 'Mobile horizontal overflow'
                await js("window.scrollTo(0,0)")
                await screenshot('mobile-map.png')
                await js("document.querySelector('.light-inspector').scrollIntoView({block:'start'})")
                await screenshot('mobile-controls.png')
                await js("fetch('/api/fixture/map-state',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({'light.lounge':'unavailable'})})")
                await until("document.querySelector('.light-marker')?.dataset.state==='unavailable'")
                await js("document.querySelector('#removeLight').click()")
                await until("document.querySelectorAll('.light-marker').length===0 && !document.querySelector('#moveMode').disabled")
                assert len(await actions()) == 3
                # Session loss clears all map data and controls.
                await js("fetch('/api/auth/logout',{method:'POST'})")
                await until("document.querySelector('#mapDashboard').hidden && !document.querySelector('#signIn').hidden")
                assert await js("document.querySelector('#lightMarkers').childElementCount") == 0
                assert await js("fetch('/api/map/lights').then(r=>r.status)") == 401
                await js("fetch('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:'admin',password:'test-only-password-123'})})")
                await cdp('Emulation.setTouchEmulationEnabled', {'enabled': False})
                # Every page renders the same menu and identifies the active page.
                for path in ('/', '/map', '/home-assistant', '/queries', '/voices', '/cameras', '/models', '/training', '/bench', '/devices', '/account', '/users'):
                    await cdp('Page.navigate', {'url':base+path})
                    await until("location.pathname==="+json.dumps(path)+" && document.readyState==='complete' && document.querySelectorAll('.adam-nav-links a').length===12")
                    assert await js("document.querySelector('.adam-nav-links [aria-current=page]').getAttribute('href')") == path
                    await js("document.querySelector('.adam-nav-menu summary').click()")
                    assert await js("document.querySelector('.adam-nav-menu').open")
                    await cdp('Input.dispatchKeyEvent', dict(type='keyDown', key='Escape', code='Escape', windowsVirtualKeyCode=27))
                    assert not await js("document.querySelector('.adam-nav-menu').open")
                    assert await js('document.documentElement.scrollWidth<=window.innerWidth'), path+' overflows'
                assert not errors, errors
                print(json.dumps(dict(placement=True, controls=True, mouse_drag=True,
                    keyboard_move=True, touch_drag=True, persistence=True, unavailable=True, mobile=True,
                    removal=True, failure_recovery=True, logout_clears=True, navigation_pages=12,
                    edit_mode=True, marker_toggle=True, pending_state=True, device_actions=3, javascript_errors=0)))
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
