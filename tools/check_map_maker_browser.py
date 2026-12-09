"""Browser workflow, invoked by check_map_lights_browser with ADAM_MAP_MAKER_CHECK=1."""
import json


async def check_maker(js, cdp, until, screenshot, actions):
    async def click(selector):
        await js(f'document.querySelector({json.dumps(selector)}).dispatchEvent(new MouseEvent("click",{{bubbles:true}}))')

    async def value(selector, value):
        await js(f"document.querySelector({json.dumps(selector)}).value={json.dumps(value)};document.querySelector({json.dumps(selector)}).dispatchEvent(new Event('change'))")

    async def point(x,y):
        return await js("(()=>{const r=document.querySelector('#makerSvg').getBoundingClientRect();return {x:r.x+r.width*"+str(x/1000)+",y:r.y+r.height*"+str(y/700)+"}})()")

    async def tap(x,y):
        pos = await point(x,y)
        await cdp('Input.dispatchMouseEvent',dict(type='mousePressed',button='left',buttons=1,clickCount=1,**pos))
        await cdp('Input.dispatchMouseEvent',dict(type='mouseReleased',button='left',buttons=0,clickCount=1,**pos))

    # Begin with an existing placement, then upload a synthetic plan via file input.
    await click('#moveMode')
    await value('#lightChoice','light.lounge')
    await click('#placeLight')
    await until("document.querySelector('.light-marker') && !document.querySelector('#moveMode').disabled")
    await click('#openMapMaker')
    assert await js("document.querySelector('#mapMaker').open")
    await js("""(async()=>{
      const c=document.createElement('canvas');c.width=1000;c.height=700;
      const g=c.getContext('2d');g.fillStyle='#e8e1d3';g.fillRect(0,0,1000,700);
      g.strokeStyle='#4e5d55';g.lineWidth=12;g.strokeRect(20,20,960,660);
      g.beginPath();g.moveTo(500,20);g.lineTo(500,680);g.stroke();
      const blob=await new Promise(r=>c.toBlob(r,'image/jpeg'));
      const files=new DataTransfer();files.items.add(new File([blob],'test-layout.jpg',{type:'image/jpeg'}));
      document.querySelector('#makerUpload').files=files.files;document.querySelector('#makerUpload').dispatchEvent(new Event('change'));
    })()""")
    await until("!document.querySelector('#newZone').disabled")
    assert await js("document.querySelectorAll('#makerZones option').length") == 0
    await click('#newZone')
    for x,y in ((20,20),(490,20),(490,680),(20,680)):
        await tap(x,y)
    await click('#finishZone')
    await value('#zoneName','Living area')
    await click('#newZone')
    for x,y in ((510,20),(980,20),(980,680),(510,680)):
        await tap(x,y)
    await click('#finishZone')
    await value('#zoneName','Kitchen')
    assert await actions() == []
    await screenshot('map-maker-draft.png')
    await click('#saveMap')
    await until("!document.querySelector('#mapMaker').open && document.querySelector('#layoutName').textContent==='My floor plan'")
    await until("document.querySelector('#floorArtwork').naturalWidth===1000")
    saved = await js("fetch('/api/map/lights').then(r=>r.json())")
    living = next(r for r in saved['rooms'] if r['name']=='Living area')
    kitchen = next(r for r in saved['rooms'] if r['name']=='Kitchen')
    light = next(d for d in saved['devices'] if d['entity_id']=='light.lounge')
    assert light['room_id']==living['id'] and light['x']==250
    # Rename and drag a corner; undo and redo work without sending commands.
    await click('#openMapMaker')
    await value('#makerZones',living['id'])
    await value('#zoneName','Lounge')
    source = await point(490,680); target = await point(470,650)
    await cdp('Input.dispatchMouseEvent',dict(type='mousePressed',button='left',buttons=1,clickCount=1,**source))
    await cdp('Input.dispatchMouseEvent',dict(type='mouseMoved',button='left',buttons=1,**target))
    await cdp('Input.dispatchMouseEvent',dict(type='mouseReleased',button='left',buttons=0,clickCount=1,**target))
    assert abs(await js("Number(document.querySelector('[data-corner=\"2\"]').getAttribute('cx'))")-470)<2
    await click('#undoZone')
    undone = await js("Number(document.querySelector('[data-corner=\"2\"]').getAttribute('cx'))")
    assert abs(undone-490)<2, undone
    await click('#redoZone')
    # Keyboard movement and adding/removing corners are also available.
    await js("document.querySelector('[data-corner=\"2\"]').focus()")
    await cdp('Input.dispatchKeyEvent',dict(type='keyDown',key='ArrowLeft',code='ArrowLeft',windowsVirtualKeyCode=37))
    assert abs(await js("Number(document.querySelector('[data-corner=\"2\"]').getAttribute('cx'))")-465)<2
    before_points = await js("document.querySelector('.maker-zone[data-selected=true]').getAttribute('points')")
    await click('.maker-add')
    assert await js("document.querySelectorAll('.maker-handle').length") == 5
    await click('#deleteCorner')
    assert await js("document.querySelectorAll('.maker-handle').length") == 4
    assert await js("document.querySelector('.maker-zone[data-selected=true]').getAttribute('points')") == before_points
    # Labels move independently of boundaries, support undo/redo, and stay inside.
    label_selector='.maker-label[data-label-zone="'+living['id']+'"]'
    async def label_point():
        return await js("(()=>{const n=document.querySelector("+json.dumps(label_selector)+");return [Number(n.getAttribute('x')),Number(n.getAttribute('y'))]})()")
    original_label=await label_point()
    source=await point(*original_label); target=await point(200,300)
    await cdp('Input.dispatchMouseEvent',dict(type='mousePressed',button='left',buttons=1,clickCount=1,**source))
    await cdp('Input.dispatchMouseEvent',dict(type='mouseMoved',button='left',buttons=1,**target))
    await cdp('Input.dispatchMouseEvent',dict(type='mouseReleased',button='left',buttons=0,clickCount=1,**target))
    moved_label=await label_point()
    assert abs(moved_label[0]-200)<2 and abs(moved_label[1]-300)<2,moved_label
    assert await js("document.querySelector('.maker-zone[data-selected=true]').getAttribute('points')")==before_points
    await click('#undoZone');assert await label_point()==original_label
    await click('#redoZone');assert await label_point()==moved_label
    await js('document.querySelector('+json.dumps(label_selector)+').focus()')
    await cdp('Input.dispatchKeyEvent',dict(type='keyDown',key='ArrowRight',code='ArrowRight',windowsVirtualKeyCode=39))
    saved_label=await label_point()
    assert saved_label[0]==moved_label[0]+5
    source=await point(*saved_label);target=await point(800,300)
    await cdp('Input.dispatchMouseEvent',dict(type='mousePressed',button='left',buttons=1,clickCount=1,**source))
    await cdp('Input.dispatchMouseEvent',dict(type='mouseMoved',button='left',buttons=1,**target))
    await cdp('Input.dispatchMouseEvent',dict(type='mouseReleased',button='left',buttons=0,clickCount=1,**target))
    assert await label_point()==saved_label
    await click('#resetZoneLabel');assert await label_point()==original_label
    await click('#undoZone');assert await label_point()==saved_label
    await click('#saveMap')
    await until("!document.querySelector('#mapMaker').open")
    await until("document.querySelector('#roomChoice').textContent.includes('Lounge')")
    saved_zone=await js("fetch('/api/map/lights').then(r=>r.json()).then(s=>s.rooms.find(r=>r.id==="+json.dumps(living['id'])+"))")
    assert saved_zone['label_position']==saved_label
    assert await js("(()=>{const n=document.querySelector('[data-room="+living['id']+"] .room-label');return [Number(n.getAttribute('x')),Number(n.getAttribute('y')),getComputedStyle(n).display]})()") == saved_label+['block']
    # Drag a placed light into the other zone: assignment and shading follow it.
    await js("document.querySelector('#floorSurface').scrollIntoView({block:'center'})")
    source = await js("(()=>{const r=document.querySelector('.light-marker').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()")
    target = await js("(()=>{const r=document.querySelector('#floorSurface').getBoundingClientRect();return {x:r.x+r.width*.75,y:r.y+r.height*.5}})()")
    await cdp('Input.dispatchMouseEvent',dict(type='mousePressed',button='left',buttons=1,clickCount=1,**source))
    await cdp('Input.dispatchMouseEvent',dict(type='mouseMoved',button='left',buttons=1,**target))
    await cdp('Input.dispatchMouseEvent',dict(type='mouseReleased',button='left',buttons=0,clickCount=1,**target))
    await until("document.querySelector('#roomChoice').value==="+json.dumps(kitchen['id'])+" && !document.querySelector('#moveMode').disabled")
    assert await actions() == []
    await click('#moveMode'); await click('.light-marker')
    await until("document.querySelector('.light-marker').dataset.state==='on' && !document.querySelector('#moveMode').disabled")
    assert await js("document.querySelector('[data-room="+kitchen['id']+"]').dataset.illumination") == 'on'
    # Persistence and no-edit cancellation.
    await js('window.makerReload=true')
    await cdp('Page.reload')
    await until("!window.makerReload && document.querySelector('.light-marker')?.dataset.state==='on'")
    await click('#openMapMaker'); await click('#cancelMap')
    assert not await js("document.querySelector('#mapMaker').open")
    # Touch drawing in the scrollable map; the page itself never overflows.
    await cdp('Emulation.setDeviceMetricsOverride',dict(width=390,height=1000,deviceScaleFactor=1,mobile=True))
    await cdp('Emulation.setTouchEmulationEnabled',dict(enabled=True))
    await click('#openMapMaker')
    await until("document.querySelector('#makerImage').complete")
    assert await label_point()==saved_label
    assert await js('document.documentElement.scrollWidth<=innerWidth')
    assert await js("document.querySelector('#mapMaker').scrollWidth<=document.querySelector('#mapMaker').clientWidth")
    source = await point(20,20)
    await cdp('Input.dispatchTouchEvent',dict(type='touchStart',touchPoints=[source]))
    await cdp('Input.dispatchTouchEvent',dict(type='touchMove',touchPoints=[dict(x=source['x']+12,y=source['y']+10)]))
    await cdp('Input.dispatchTouchEvent',dict(type='touchEnd',touchPoints=[]))
    touched = await js("Number(document.querySelector('[data-corner=\"0\"]').getAttribute('cx'))")
    assert touched > 30, touched
    source=await point(*saved_label)
    await cdp('Input.dispatchTouchEvent',dict(type='touchStart',touchPoints=[source]))
    await cdp('Input.dispatchTouchEvent',dict(type='touchMove',touchPoints=[dict(x=source['x']+15,y=source['y']+10)]))
    await cdp('Input.dispatchTouchEvent',dict(type='touchEnd',touchPoints=[]))
    assert (await label_point())[0]>saved_label[0]+10
    await click('#makerPan')
    pan = await js("(()=>{const r=document.querySelector('.maker-scroll').getBoundingClientRect();return {x:r.x+250,y:r.y+150}})()")
    await cdp('Input.dispatchTouchEvent',dict(type='touchStart',touchPoints=[pan]))
    await cdp('Input.dispatchTouchEvent',dict(type='touchMove',touchPoints=[dict(x=pan['x']-100,y=pan['y'])]))
    await cdp('Input.dispatchTouchEvent',dict(type='touchEnd',touchPoints=[]))
    await until("document.querySelector('.maker-scroll').scrollLeft>10")
    assert await js("Number(document.querySelector('[data-corner=\"0\"]').getAttribute('cx'))") == touched
    await screenshot('map-maker-mobile.png')
    await js("fetch('/api/auth/logout',{method:'POST'})")
    await until("!document.querySelector('#mapMaker').open && document.querySelector('#mapDashboard').hidden")
    assert await js("document.querySelector('#makerImage').getAttribute('src')") is None
    assert await js("document.querySelector('#makerSvg').childElementCount") == 0
    print(json.dumps(dict(upload_jpeg=True,draw_zones=True,rename=True,corner_drag=True,keyboard_corner=True,
                         undo_redo=True,add_delete_corner=True,save_reload=True,marker_migration=True,
                         marker_drag=True,illumination=True,mobile=True,touch_corner=True,touch_pan=True,logout_clears=True,
                         label_drag=True,label_keyboard=True,label_touch=True,label_persistence=True,label_reset=True)))
