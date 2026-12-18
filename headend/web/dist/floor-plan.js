'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const svgNS = 'http://www.w3.org/2000/svg';
  let data = null, roomId = 'living', lightId = '', editing = false, busy = false;
  let timer, reader, generation = 0, drag = null, controlsKey = '', authenticated = false;
  let canEdit = false, canControl = false;
  const mapMaker = new window.AdamMapMaker(api, async result => {
    editing = true;
    cancelRead(); await refresh();
    $('mapNotice').textContent = `Map saved. ${result.kept} markers kept, ${result.reassigned} reassigned, ${result.unplaced} now unplaced. Use Edit mode to place or drag lights.`;
  });
  const wallRequested = new URLSearchParams(location.search).get('wall') === '1';
  const kioskEmbedded = new URLSearchParams(location.search).get('kiosk') === '1';
  if (kioskEmbedded) document.body.classList.add('kiosk-map');
  const wallIdleMs = 150000;
  let wallEnabled = false, wallSleeping = false, wallTimer, wallHeartbeat, wallBlockUntil = 0;
  let wallLastActivity = Date.now();
  if (wallRequested) $('signIn').querySelector('a').href = '/?next=%2Fmap%3Fwall%3D1';
  const markers = new Map(), rooms = new Map(), lampGlows = new Map();
  const node = (tag, text = '', cls = '') => {
    const n = document.createElement(tag); n.textContent = text; n.className = cls; return n;
  };
  const svg = (tag, attrs) => {
    const n = document.createElementNS(svgNS, tag);
    for (const [key, value] of Object.entries(attrs)) n.setAttribute(key, value);
    return n;
  };
  const currentLight = () => data?.devices.find(d => d.entity_id === lightId);
  const viewport = () => data?.viewport || {x: 0, y: 0, width: 1000, height: 700};
  function inside(room, x, y) {
    const b = room.bounds;
    if (x < b.x || x > b.x+b.width || y < b.y || y > b.y+b.height) return false;
    if (!room.points) return true;
    let hit = false;
    for (let i = 0, j = room.points.length-1; i < room.points.length; j = i++) {
      const [ax, ay] = room.points[i], [bx, by] = room.points[j];
      if (Math.abs((x-ax)*(by-ay)-(y-ay)*(bx-ax)) < 1e-7 && x >= Math.min(ax,bx) && x <= Math.max(ax,bx) && y >= Math.min(ay,by) && y <= Math.max(ay,by)) return true;
      if ((ay > y) !== (by > y) && x < (bx-ax)*(y-ay)/(by-ay)+ax) hit = !hit;
    }
    return hit;
  }
  const roomAt = (x, y) => data?.rooms.find(r => inside(r, x, y));
  const active = () => authenticated && !document.hidden && !wallSleeping;
  function cancelRead() { generation++; reader?.abort(); reader = null; clearTimeout(timer); }
  function signedOut() {
    mapMaker.close();
    stopWall();
    authenticated = false; cancelRead(); data = null; drag = null; lightId = '';
    markers.clear(); rooms.clear(); lampGlows.clear(); $('lightMarkers').replaceChildren(); $('floorSvg').replaceChildren();
    window.AdamMapArtwork.clear($('floorArtwork')); $('floorArtwork').hidden = true;
    $('roomLights').replaceChildren(); $('lightControls').replaceChildren(); $('lightChoice').replaceChildren();
    $('roomChoice').replaceChildren(); $('lightName').textContent = ''; $('lightState').textContent = '';
    $('mapNotice').textContent = ''; $('controlResult').textContent = ''; $('mapDashboard').hidden = true; $('signIn').hidden = false;
  }
  async function api(path, options = {}) {
    const response = await fetch(path, {cache: 'no-store', ...options});
    if (response.status === 401) signedOut();
    const result = await response.json();
    if (!response.ok) throw Error(typeof result.detail === 'string' ? result.detail : `Request failed (${response.status}). Check your entries.`);
    return result;
  }
  const json = (method, body) => ({method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  function unknown() {
    if (!data) return;
    data.checked_at = null;
    data.devices.forEach(d => { d.state = 'unavailable'; d.controls = []; });
    data.rooms.forEach(r => { r.state = r.assigned_count ? 'unknown' : 'unassigned'; r.on_count = 0; r.unknown_count = r.assigned_count; });
    render();
  }
  async function refresh(afterMutation = false) {
    clearTimeout(timer);
    if (!active() || (busy && !afterMutation) || drag || reader) { if (active()) timer = setTimeout(refresh, 1000); return; }
    const epoch = generation, controller = new AbortController(); reader = controller;
    const timeout = setTimeout(() => controller.abort(), 18000);
    try {
      const next = await api('/api/map/lights', {signal: controller.signal});
      if (epoch !== generation || !active()) return;
      if (!data) $('mapNotice').textContent = '';
      if (data?.layout !== next.layout) {
        rooms.clear(); markers.clear(); lampGlows.clear(); $('floorSvg').replaceChildren(); $('lightMarkers').replaceChildren();
        if (!next.rooms.some(r => r.id === roomId)) roomId = next.rooms[0].id;
      }
      data = next;
      if (data.layout_error) $('mapNotice').textContent = data.layout_error;
      if (lightId && !currentLight()) lightId = '';
      $('mapDashboard').hidden = false; $('signIn').hidden = true;
      render(); fitWall();
      $('mapStatus').textContent = data.error || (data.checked_at ? `Checked ${new Date(data.checked_at*1000).toLocaleTimeString()}` : 'Status unavailable');
    } catch (error) {
      if (epoch !== generation || !active()) return;
      unknown(); $('mapStatus').textContent = 'Status unavailable · retrying';
      if (!data) $('mapNotice').textContent = 'Could not load the map. Retrying…';
    } finally {
      $('wallStatus').textContent = $('mapStatus').textContent;
      clearTimeout(timeout); if (reader === controller) reader = null;
      if (epoch === generation && active()) timer = setTimeout(refresh, 5000);
    }
  }
  function fitWall() {
    if ((!wallEnabled && !kioskEmbedded) || !data) return;
    const v = viewport(), ratio = (data.aspect_ratio || 10/7)*(v.width/1000)/(v.height/700);
    const availableHeight = kioskEmbedded ? $('mapDashboard').clientHeight-4 : innerHeight-130;
    $('floorWorkspace').style.setProperty('--wall-map-width', Math.max(100, Math.floor(availableHeight*ratio))+'px');
  }
  function armWall(reset = true) {
    clearTimeout(wallTimer);
    if (!wallEnabled || wallSleeping) return;
    if (reset) wallLastActivity = Date.now();
    wallTimer = setTimeout(sleepWall, Math.max(0, wallIdleMs-(Date.now()-wallLastActivity)));
  }
  function sleepWall() {
    if (!wallEnabled || wallSleeping) return;
    if (busy || drag) { wallTimer = setTimeout(sleepWall, 1000); return; }
    wallSleeping = true; clearTimeout(wallTimer); cancelRead();
    $('wallSleep').hidden = false;
    $('mapDashboard').inert = true;
    $('wallControls').inert = true;
    requestAnimationFrame(() => { if (wallSleeping) $('wallSleep').classList.add('dark'); });
    $('wallSleep').focus({preventScroll: true});
  }
  function wakeWall() {
    wallSleeping = false; wallBlockUntil = Date.now()+600;
    $('wallSleep').classList.remove('dark'); $('wallSleep').hidden = true;
    $('mapDashboard').inert = false; $('wallControls').inert = false;
    $('darkenWall').focus({preventScroll: true});
    unknown(); $('mapStatus').textContent = 'Refreshing light status\u2026';
    $('wallStatus').textContent = $('mapStatus').textContent;
    armWall(); refresh();
  }
  function stopWall() {
    clearTimeout(wallTimer); clearInterval(wallHeartbeat);
    wallEnabled = false; wallSleeping = false;
    document.body.classList.remove('wall-display');
    $('wallControls').hidden = true; $('wallSetup').hidden = true;
    $('wallSleep').hidden = true; $('wallSleep').classList.remove('dark');
    $('mapDashboard').inert = false; $('wallControls').inert = false;
  }
  function startWall() {
    wallEnabled = true; editing = false; canEdit = false;
    document.body.classList.add('wall-display');
    $('wallSetup').hidden = true; $('wallControls').hidden = false; $('moveMode').hidden = true;
    $('openMapMaker').hidden = true; mapMaker.close();
    $('mapHelp').textContent = canControl ? 'Tap a light to switch it on or off.' : 'View-only display.';
    history.replaceState(null, '', '/map?wall=1');
    $('signIn').querySelector('a').href = '/?next=%2Fmap%3Fwall%3D1';
    fitWall(); armWall(); clearInterval(wallHeartbeat);
    // Keep a revocable display session alive without polling HA while the map is dark.
    wallHeartbeat = setInterval(async () => {
      if (!authenticated || document.hidden) return;
      try { const auth = await api('/api/auth/status'); if (!auth.authenticated) signedOut(); }
      catch { /* Wake refresh reports connection problems without showing stale states as live. */ }
    }, 60000);
  }
  for (const type of ['pointerdown', 'pointerup', 'click', 'keydown']) {
    document.addEventListener(type, event => {
      if (!wallEnabled) return;
      if (wallSleeping) {
        event.preventDefault(); event.stopImmediatePropagation(); wakeWall(); return;
      }
      if (Date.now() < wallBlockUntil) { event.preventDefault(); event.stopImmediatePropagation(); return; }
      if (type === 'pointerdown' || type === 'keydown') armWall();
    }, {capture: true, passive: false});
  }
  $('enableWall').onclick = async () => {
    $('enableWall').disabled = true;
    try {
      await api('/api/account/wall-display', json('POST', {}));
      const auth = await api('/api/auth/status');
      if (!auth.authenticated || !auth.user?.wall_display) { signedOut(); return; }
      canControl = auth.user.role === 'controller';
      startWall(); render(); refresh();
    } catch (error) { $('mapNotice').textContent = error.message; }
    finally { $('enableWall').disabled = false; }
  };
  $('darkenWall').onclick = sleepWall;
  $('leaveWall').onclick = async () => {
    if (!confirm('Sign out this wall display?')) return;
    try { await api('/api/auth/logout', json('POST', {})); signedOut(); }
    catch (error) { $('mapNotice').textContent = error.message; }
  };
  window.addEventListener('resize', fitWall);
  function chooseRoom(id) { roomId = id; render(); }
  function chooseLight(id) {
    const changed = lightId !== id;
    lightId = id; const light = currentLight();
    if (light?.room_id) roomId = light.room_id;
    if (changed) { controlsKey = ''; $('controlResult').textContent = ''; }
    render();
  }
  function point(event) {
    const rect = $('floorSurface').getBoundingClientRect();
    const v = viewport();
    return {x: Math.round(v.x+(event.clientX-rect.left)/rect.width*v.width), y: Math.round(v.y+(event.clientY-rect.top)/rect.height*v.height)};
  }
  function buildRooms() {
    if (rooms.size) return;
    const art = !!data.background_url;
    $('layoutName').textContent = data.name;
    $('layoutSummary').textContent = `${data.rooms.length} spaces · One home`;
    const v = viewport();
    $('floorSurface').style.aspectRatio = String((data.aspect_ratio || 10/7)*(v.width/1000)/(v.height/700));
    $('floorSvg').setAttribute('viewBox', `${v.x} ${v.y} ${v.width} ${v.height}`);
    Object.assign($('floorArtwork').style, {left: `${-v.x/v.width*100}%`, top: `${-v.y/v.height*100}%`, width: `${1000/v.width*100}%`, height: `${700/v.height*100}%`});
    $('floorScroll').classList.toggle('has-artwork', art);
    $('floorArtwork').hidden = !art;
    if (art) { window.AdamMapArtwork.clear($('floorArtwork')); window.AdamMapArtwork.render($('floorArtwork'), data.background_url); }
    else window.AdamMapArtwork.clear($('floorArtwork'));
    const defs = svg('defs', {}); $('floorSvg').append(defs);
    const lampGradient = svg('radialGradient', {id: 'lampGlow', cx: '.5', cy: '.5', r: '.5'});
    lampGradient.append(svg('stop', {offset: '0%', 'stop-color': '#fff4ce', 'stop-opacity': 1}),
      svg('stop', {offset: '28%', 'stop-color': '#ffe1a0', 'stop-opacity': .8}),
      svg('stop', {offset: '65%', 'stop-color': '#ffd17a', 'stop-opacity': .3}),
      svg('stop', {offset: '100%', 'stop-color': '#ffc66b', 'stop-opacity': 0}));
    defs.append(lampGradient);
    for (const room of data.rooms) {
      const b = room.bounds, group = svg('g', {class: 'floor-room', role: 'button', tabindex: 0, 'data-room': room.id});
      const shape = room.points ? svg('polygon', {points: room.points.map(p => p.join(',')).join(' '), class: 'room-floor'}) : svg('rect', {x: b.x, y: b.y, width: b.width, height: b.height, rx: 6, class: 'room-floor'});
      const gradient = svg('radialGradient', {id: 'roomGlow-'+room.id, gradientUnits: 'userSpaceOnUse', r: Math.max(b.width,b.height)*.9});
      gradient.append(svg('stop', {offset: '0%', 'stop-color': '#fff8db', 'stop-opacity': 1}),
        svg('stop', {offset: '55%', 'stop-color': '#ffe3a0', 'stop-opacity': .7}),
        svg('stop', {offset: '100%', 'stop-color': '#ffcf70', 'stop-opacity': 0}));
      defs.append(gradient);
      const glow = shape.cloneNode(); glow.setAttribute('class', 'room-illumination'); glow.setAttribute('fill', `url(#roomGlow-${room.id})`);
      group.append(shape, glow);
      const clip = svg('clipPath', {id: 'roomClip-'+room.id, clipPathUnits: 'userSpaceOnUse'});
      const boundary = shape.cloneNode(); boundary.removeAttribute('class');
      clip.append(boundary); defs.append(clip);
      const label = room.label_position || room.anchor;
      const title = svg('text', {x: art ? label[0] : b.x+16, y: art ? label[1] : b.y+27, class: 'room-label'}); title.textContent = room.name;
      if (art) { title.setAttribute('text-anchor','middle'); title.setAttribute('dominant-baseline','central'); }
      const count = svg('text', {x: b.x+16, y: b.y+46, class: 'room-count'});
      group.append(title, count); rooms.set(room.id, group); $('floorSvg').append(group);
      group.addEventListener('click', event => {
        if (busy || !editing) return;
        const p = point(event);
        chooseRoom(room.id);
        if (editing && currentLight()?.assignable) place(room.id, p.x, p.y);
      });
      group.addEventListener('keydown', event => {
        if (editing && (event.key === 'Enter' || event.key === ' ')) { event.preventDefault(); chooseRoom(room.id); }
      });
    }
    $('floorSvg').append(svg('g', {id: 'lampGlowLayer', 'aria-hidden': 'true', 'pointer-events': 'none'}));
    if (art) return;
    $('floorSvg').append(svg('path', {class: 'floor-walls', d: 'M70 120H930V620H70Z M430 120V230 M430 278V500 M700 120V400 M700 450V500 M430 365H510 M560 365H758 M808 365H930 M70 500H145 M270 500H475 M520 500H600 M650 500H760 M810 500H930 M565 500V535 M565 578V620'}));
    $('floorSvg').append(svg('path', {class: 'floor-doors', d: 'M430 230A48 48 0 0 1 478 278H430 M145 500A62 62 0 0 0 207 562V500 M510 365A50 50 0 0 0 560 415H510 M758 365A50 50 0 0 1 808 415H758 M700 400A50 50 0 0 1 650 450V400 M475 500A45 45 0 0 0 520 545H475 M600 500A50 50 0 0 1 650 550H600 M760 500A50 50 0 0 1 810 550H760 M565 535A43 43 0 0 0 608 578H565'}));
  }
  function markerPosition(button, x, y) {
    const v = viewport();
    button.style.left = `${(x-v.x)/v.width*100}%`; button.style.top = `${(y-v.y)/v.height*100}%`;
    button.dataset.labelAbove = String(y > v.y+v.height-65);
    button.dataset.labelEdge = x < v.x+70 ? 'left' : x > v.x+v.width-70 ? 'right' : '';
  }
  function addMarker(light) {
    const button = node('button', '☼', 'light-marker'); button.type = 'button'; button.dataset.entity = light.entity_id;
    let press = null;
    button.append(node('span', light.name, 'light-marker-label'));
    button.addEventListener('click', event => {
      const blocked = event.detail !== 0 && (press?.moved || press?.blocked); press = null;
      if (busy || blocked) return;
      chooseLight(light.entity_id);
      const current = currentLight();
      if (!editing && current?.assignable && ['on','off'].includes(current.state)) act(current.state === 'on' ? 'off' : 'on', null);
    });
    button.addEventListener('pointerdown', event => {
      press = {x: event.clientX, y: event.clientY, moved: false, blocked: busy};
      if (!editing && !busy && event.button === 0) button.setPointerCapture(event.pointerId);
      if (!editing || busy || event.button !== 0) return;
      event.preventDefault(); button.focus({preventScroll: true});
      chooseLight(light.entity_id); if (!currentLight()?.assignable) return;
      cancelRead(); const p = point(event);
      drag = {id: light.entity_id, button, pointer: event.pointerId, start: p, originX: currentLight().x, originY: currentLight().y, x: currentLight().x, y: currentLight().y};
      button.setPointerCapture(event.pointerId);
    });
    button.addEventListener('pointermove', event => {
      if (press && Math.hypot(event.clientX-press.x, event.clientY-press.y) > 6) press.moved = true;
      if (drag?.button !== button || drag.pointer !== event.pointerId) return;
      const p = point(event); drag.x = drag.originX+p.x-drag.start.x; drag.y = drag.originY+p.y-drag.start.y;
      markerPosition(button, drag.x, drag.y);
      if (currentLight()?.is_lamp) renderLampGlow(currentLight(), drag.x, drag.y, roomAt(drag.x, drag.y)?.id || null);
    });
    button.addEventListener('pointerup', event => {
      if (drag?.button !== button) return;
      const moved = drag; drag = null;
      if (button.hasPointerCapture(event.pointerId)) button.releasePointerCapture(event.pointerId);
      if (Math.hypot(moved.x-moved.originX, moved.y-moved.originY) < 4) { render(); refresh(); return; }
      const room = roomAt(moved.x, moved.y);
      if (room) place(room.id, moved.x, moved.y);
      else { $('mapNotice').textContent = 'Drop the marker inside a room.'; render(); refresh(); }
    });
    button.addEventListener('pointercancel', () => { press = null; drag = null; render(); refresh(); });
    button.addEventListener('keydown', event => {
      if (!editing || busy || !['ArrowUp','ArrowDown','ArrowLeft','ArrowRight'].includes(event.key)) return;
      event.preventDefault(); chooseLight(light.entity_id);
      const d = currentLight(), step = event.shiftKey ? 2 : 10;
      const x = d.x + (event.key === 'ArrowRight' ? step : event.key === 'ArrowLeft' ? -step : 0);
      const y = d.y + (event.key === 'ArrowDown' ? step : event.key === 'ArrowUp' ? -step : 0);
      const room = roomAt(x, y); if (room) place(room.id, x, y);
    });
    markers.set(light.entity_id, button); $('lightMarkers').append(button); return button;
  }
  function options(select, rows, placeholder) {
    const signature = JSON.stringify(rows);
    if (select.dataset.options === signature) return;
    select.dataset.options = signature; select.replaceChildren();
    if (placeholder) select.add(new Option(placeholder, ''));
    rows.forEach(([id, name]) => select.add(new Option(name, id)));
  }
  function renderLampGlow(light, x = light.x, y = light.y, room = light.room_id) {
    let glow = lampGlows.get(light.entity_id);
    if (!glow) {
      glow = svg('ellipse', {class: 'lamp-illumination', fill: 'url(#lampGlow)'});
      glow.dataset.entity = light.entity_id;
      lampGlows.set(light.entity_id, glow); $('lampGlowLayer').append(glow);
    }
    // Compensate for the artwork's aspect ratio so the pool stays circular.
    const radius = 90, yScale = (data.aspect_ratio || 10/7)*700/1000;
    glow.setAttribute('cx', x); glow.setAttribute('cy', y);
    glow.setAttribute('rx', radius); glow.setAttribute('ry', radius*yScale);
    if (room) glow.setAttribute('clip-path', `url(#roomClip-${room})`);
    else glow.removeAttribute('clip-path');
    const level = Math.max(0, Math.min(1, light.brightness || 0));
    const on = room && light.assignable && light.state === 'on' && Number.isFinite(x) && Number.isFinite(y);
    glow.style.opacity = on ? String(.85*level) : '0';
  }
  function render() {
    if (!data) return;
    buildRooms();
    for (const room of data.rooms) {
      const group = rooms.get(room.id); group.dataset.state = room.state;
      const general = data.devices.filter(d => d.room_id === room.id && !d.is_lamp);
      const on = general.filter(d => d.state === 'on');
      group.dataset.illumination = on.length ? 'on' : general.some(d => d.state === 'unavailable') ? 'unknown' : room.assigned_count ? 'off' : 'unassigned';
      group.dataset.unknown = String(room.unknown_count > 0);
      const level = Math.min(1, Math.max(0, ...on.map(d => d.brightness || 0)));
      group.style.setProperty('--room-glow', String(.18+.44*level));
      group.style.setProperty('--room-dim', String(.16*(1-level)));
      const anchor = room.anchor || [room.bounds.x+room.bounds.width/2, room.bounds.y+room.bounds.height/2];
      const gradient = document.getElementById('roomGlow-'+room.id);
      gradient.setAttribute('cx', on.length ? on.reduce((sum,d) => sum+d.x, 0)/on.length : anchor[0]);
      gradient.setAttribute('cy', on.length ? on.reduce((sum,d) => sum+d.y, 0)/on.length : anchor[1]);
      group.setAttribute('tabindex', editing ? '0' : '-1');
      group.setAttribute('role', editing ? 'button' : 'group');
      if (editing) group.setAttribute('aria-pressed', String(room.id === roomId));
      else group.removeAttribute('aria-pressed');
      const description = room.assigned_count ? `${room.on_count} on · ${room.assigned_count} placed${room.unknown_count ? ` · ${room.unknown_count} unavailable` : ''}` : 'No lights placed';
      group.setAttribute('aria-label', `${room.name}: ${description}`); group.querySelector('.room-count').textContent = description;
    }
    const placedLamps = new Set(data.devices.filter(d => d.room_id && d.is_lamp).map(d => d.entity_id));
    for (const [id, glow] of lampGlows) if (!placedLamps.has(id)) { glow.remove(); lampGlows.delete(id); }
    for (const light of data.devices.filter(d => placedLamps.has(d.entity_id))) renderLampGlow(light);
    const placed = new Set(data.devices.filter(d => d.room_id).map(d => d.entity_id));
    for (const [id, button] of markers) if (!placed.has(id)) { button.remove(); markers.delete(id); }
    for (const light of data.devices.filter(d => d.room_id)) {
      const button = markers.get(light.entity_id) || addMarker(light);
      markerPosition(button, light.x, light.y); button.dataset.state = light.state; button.dataset.lamp = String(!!light.is_lamp);
      button.querySelector('span').textContent = light.name;
      const available = light.assignable && ['on','off'].includes(light.state);
      const hint = !canControl ? 'View-only access.' : editing ? 'Drag or use arrow keys to move. Clicking does not switch the light.' : available ? `Click to turn ${light.state === 'on' ? 'off' : 'on'}.` : 'Control unavailable.';
      button.setAttribute('aria-label', `${light.name}: ${light.state}. ${hint}`);
      button.setAttribute('aria-pressed', String(editing ? light.entity_id === lightId : light.state === 'on'));
      button.setAttribute('aria-disabled', String(busy || (!editing && !available)));
      button.dataset.selected = String(light.entity_id === lightId);
      button.title = `${light.name} · ${light.state}. ${hint}`;
    }
    options($('roomChoice'), data.rooms.map(r => [r.id, r.name])); $('roomChoice').value = roomId;
    options($('lightChoice'), data.devices.map(d => [d.entity_id, `${d.name}${d.room_id ? '' : ' · not placed'}`]), 'Choose an imported light');
    $('lightChoice').value = lightId; $('lightEmpty').hidden = data.devices.length > 0;
    $('roomTitle').textContent = data.rooms.find(r => r.id === roomId)?.name || 'Room';
    const roomLights = data.devices.filter(d => d.room_id === roomId);
    const signature = JSON.stringify(roomLights.map(d => [d.entity_id, d.name, d.state, d.entity_id === lightId]));
    if ($('roomLights').dataset.signature !== signature) {
      $('roomLights').dataset.signature = signature; $('roomLights').replaceChildren();
      for (const d of roomLights) {
        const button = node('button', d.name); button.append(node('small', d.state));
        button.setAttribute('aria-pressed', String(d.entity_id === lightId)); button.onclick = () => { if (!busy) chooseLight(d.entity_id); };
        $('roomLights').append(button);
      }
      if (!roomLights.length) $('roomLights').append(node('p', 'No lights placed in this room yet.', 'help'));
    }
    const light = currentLight(); $('lightDetail').hidden = !light;
    if (light) {
      $('lightName').textContent = light.name;
      $('lightState').textContent = `${light.state === 'on' ? 'On' : light.state === 'off' ? 'Off' : 'Status unavailable'}${light.state === 'on' && light.brightness_known ? ` · ${Math.round(light.brightness*100)}% brightness` : ''}${!light.assignable ? ' · disabled or removed from inventory' : ''}`;
      if (light.is_lamp) $('lightState').textContent += ' · Lamp: glow follows its position';
      renderControls(light);
      $('placeLight').textContent = light.room_id ? 'Move to selected room' : 'Place in this room';
      $('placeLight').disabled = !editing || busy || !light.assignable; $('removeLight').disabled = !editing || busy || !light.room_id;
    }
    $('roomChoice').disabled = busy; $('lightChoice').disabled = busy; $('moveMode').disabled = busy;
    $('openMapMaker').disabled = busy;
    $('floorSurface').classList.toggle('editing', editing); $('moveMode').setAttribute('aria-pressed', String(editing));
    $('moveMode').textContent = editing ? 'Edit mode: On' : 'Edit mode: Off';
    $('placementActions').hidden = !editing; $('editHelp').hidden = !editing;
    $('lightInspector').hidden = !editing;
    $('floorWorkspace').classList.toggle('viewing', !editing);
  }
  function renderControls(light) {
    const key = JSON.stringify([light.entity_id, light.controls, light.assignable]);
    if (controlsKey !== key) {
      controlsKey = key; $('lightControls').replaceChildren();
      for (const c of light.controls.filter(c => canEdit || (canControl && ['on','off'].includes(c.key)))) {
        if (!c.kind) {
          const button = node('button', c.label, c.key === 'on' ? 'primary' : 'secondary');
          button.onclick = () => act(c.key, null); $('lightControls').append(button); continue;
        }
        const form = node('form'), label = node('label', c.label), input = node('input');
        input.setAttribute('aria-label', c.label+' for '+light.name);
        if (c.kind === 'color') { input.type = 'color'; input.value = '#ffffff'; }
        else {
          input.type = 'range'; input.min = c.min; input.max = c.max; input.step = c.step;
          input.value = c.key === 'brightness' ? Math.round(light.brightness*100) : Math.round((c.min+c.max)/2);
          input.dataset.control = c.key;
          const output = node('output', input.value); input.oninput = () => { input.dataset.dirty = 'true'; output.value = input.value; };
          label.append(output);
        }
        const button = node('button', 'Apply', 'secondary'); button.type = 'submit'; label.append(input); form.append(label, button);
        form.onsubmit = event => { event.preventDefault(); act(c.key, c.kind === 'color' ? input.value : Number(input.value)); };
        $('lightControls').append(form);
      }
      if (!light.controls.length) $('lightControls').append(node('p', 'Controls are available when this light reports its state.', 'help'));
    }
    const brightness = $('lightControls').querySelector('[data-control=brightness]');
    if (brightness && !brightness.dataset.dirty && document.activeElement !== brightness) {
      brightness.value = Math.round(light.brightness*100);
      brightness.closest('label').querySelector('output').value = brightness.value;
    }
    $('lightControls').querySelectorAll('button,input').forEach(n => { n.disabled = editing || busy || !light.assignable || light.state === 'unavailable'; });
  }
  async function mutate(path, body, method, control = false) {
    if (busy || !data || !authenticated) return false;
    busy = true; cancelRead(); render();
    const playAnswer = control && !$('mapAudio').hidden ? window.replyAudio.begin() : null;
    $('mapPlayback').replaceChildren();
    const target = $('mapNotice'); target.textContent = control ? 'Sending…' : 'Saving marker…';
    const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 45000);
    try {
      const result = await api(path, {...json(method, {...body, version: data.version}), signal: controller.signal});
      if (!authenticated) return false;
      target.textContent = control ? result.text : 'Marker saved.';
      playAnswer?.($('mapPlayback'), result);
      return true;
    } catch (error) {
      if (authenticated) target.textContent = error.name === 'AbortError' ? 'The request timed out. Check the current status before trying again; it may have reached the device.' : error.message;
      return false;
    } finally {
      clearTimeout(timeout);
      if (control) controlsKey = '';
      if (authenticated) await refresh(true);
      busy = false; if (authenticated) render();
    }
  }
  async function place(room, x = null, y = null) {
    if (!editing || !currentLight() || busy) return;
    await mutate(`/api/map/lights/${encodeURIComponent(lightId)}`, {room_id: room, x, y}, 'PUT');
    if (currentLight()?.room_id) roomId = currentLight().room_id;
    render();
  }
  function act(action, value) {
    const light = currentLight();
    if (!canControl || editing || !light || busy || light.state === 'unavailable' || !light.assignable) return;
    mutate(`/api/map/lights/${encodeURIComponent(lightId)}/actions`, {action, value}, 'POST', true);
  }
  $('roomChoice').onchange = () => chooseRoom($('roomChoice').value);
  $('openMapMaker').onclick = () => { if (canEdit && data && !busy) mapMaker.open(data); };
  $('lightChoice').onchange = () => chooseLight($('lightChoice').value);
  $('moveMode').onclick = () => {
    if (!canEdit) return;
    editing = !editing; render();
    $('mapHelp').textContent = editing ? 'Editing is on: drag markers or use arrow keys. Clicking markers will not switch lights. Turn Edit mode off when finished.' : 'Click a light marker to switch it on or off. Turn on Edit mode to place or move markers.';
  };
  $('placeLight').onclick = () => {
    const room = data.rooms.find(r => r.id === roomId), b = room.bounds;
    // Find a free grid position so adding lights doesn't stack them at the centre.
    const positions = [.5, .25, .75].flatMap(y => [.5, .25, .75].map(x => ({x: b.x+b.width*x, y: b.y+b.height*y}))).filter(p => inside(room, p.x, p.y));
    if (room.anchor) positions.push({x: room.anchor[0], y: room.anchor[1]});
    const p = positions.find(p => !data.devices.some(d => d.entity_id !== lightId && d.room_id === roomId && Math.hypot(d.x-p.x, d.y-p.y) < 45)) || positions[0];
    place(roomId, p.x, p.y);
  };
  $('removeLight').onclick = () => place(null);
  $('floorArtwork').onerror = () => { $('mapNotice').textContent = 'The floor-plan image could not be loaded. Reload to try again.'; };
  document.addEventListener('visibilitychange', () => {
    cancelRead(); if (!active()) { drag = null; unknown(); $('mapStatus').textContent = 'Status paused'; } else refresh();
  });
  window.addEventListener('pageshow', () => { if (authenticated) refresh(); });
  api('/api/auth/status').then(auth => {
    if(auth.user?.must_change_password){location.replace('/account');return;}
    canEdit=auth.user?.role==='admin'&&!auth.user?.wall_display&&!kioskEmbedded;canControl=auth.user?.role==='admin'||auth.user?.role==='controller';
    $('mapAudio').hidden = !canControl || wallRequested || auth.user?.wall_display || kioskEmbedded;
    if (auth.user?.role === 'controller') window.replyAudio.useDeviceVoice();
    $('moveMode').hidden=!canEdit;
    $('openMapMaker').hidden=!canEdit;
    if(!canEdit)$('mapHelp').textContent=canControl?'Click a light marker to switch it on or off.':'View-only access. Light status updates automatically.';
    authenticated = auth.authenticated; $('signIn').hidden = authenticated;
    if (authenticated) {
      if (auth.user?.wall_display) startWall();
      else $('wallSetup').hidden = !wallRequested;
      refresh();
    } else signedOut();
  }).catch(() => { $('mapNotice').textContent = 'Could not connect to ADAM. Reload to try again.'; });
})();
