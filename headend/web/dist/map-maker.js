'use strict';
// A local draft: only Save map writes to ADAM. Editing never controls devices.
window.AdamMapMaker = class {
  constructor(api, saved) {
    this.api = api; this.saved = saved;
    this.dialog = document.createElement('dialog');
    this.dialog.id = 'mapMaker';
    this.dialog.setAttribute('aria-labelledby', 'makerTitle');
    this.dialog.innerHTML = `
      <header><div><span class="eyebrow">LAYOUT &amp; ZONES</span><h2 id="makerTitle">Map maker</h2></div>
      <div class="map-tools"><button id="cancelMap">Cancel</button><button id="saveMap" class="primary">Save map</button></div></header>
      <p id="makerNotice" role="status" aria-live="polite"></p>
      <div class="maker-grid"><aside>
        <label for="makerName">Map name</label><input id="makerName" maxlength="80">
        <label for="makerUpload">Layout picture</label><input id="makerUpload" type="file" accept="image/png,image/jpeg,image/webp">
        <p class="help">PNG, JPEG or WebP, up to 20 MiB and 16 million pixels. Changes stay in this draft until saved. Replacing the picture keeps your zones; use matching framing or redraw them.</p>
        <div class="map-tools"><button id="newZone">Draw zone</button><button id="clearZones">Clear zones</button></div>
        <label for="makerZones">Zones</label><select id="makerZones" size="5" aria-label="Zones"></select>
        <label for="zoneName">Selected zone name</label><input id="zoneName" maxlength="80" placeholder="e.g. Kitchen">
        <button id="resetZoneLabel">Reset label position</button>
        <p class="help">Drag the zone name to move its label. You can also focus the label and use arrow keys (Shift for fine movement). Keep its center inside the zone.</p>
        <div class="map-tools"><button id="deleteZone">Delete zone</button><button id="deleteCorner">Delete corner</button></div>
        <div class="map-tools"><button id="undoZone">Undo</button><button id="redoZone">Redo</button></div>
        <p id="makerPlacement" class="help"></p>
        <p class="help">Lights brighten their zone. Lamps cast a smaller glow clipped to the same boundary. After saving, use Edit mode to place or drag lights.</p>
      </aside><section class="maker-picture">
        <div class="maker-toolbar"><p id="makerHelp" class="help"></p><button id="makerPan" aria-pressed="false">Pan: Off</button><label for="makerZoom">Zoom</label><select id="makerZoom"><option value="1">100%</option><option value="1.5">150%</option><option value="2">200%</option></select></div>
        <div id="drawingActions" class="map-tools" hidden><button id="finishZone">Finish zone</button><button id="undoCorner">Undo point</button><button id="cancelZone">Cancel drawing</button><span id="cornerCount"></span></div>
        <div class="maker-scroll"><div id="makerSurface"><img id="makerImage" alt="Layout preview" hidden><svg id="makerSvg" viewBox="0 0 1000 700" preserveAspectRatio="none" aria-label="Draw and edit zone boundaries"></svg></div></div>
      </section></div>`;
    document.body.append(this.dialog);
    this.$ = id => this.dialog.querySelector('#'+id);
    const on = (id, fn) => { this.$(id).onclick = fn; };
    on('cancelMap', () => this.cancel());
    this.dialog.addEventListener('cancel', event => { event.preventDefault(); this.cancel(); });
    on('saveMap', () => this.save());
    on('newZone', () => {
      if (!this.image || this.zones.length >= 40) return;
      this.drawing = []; this.selected = ''; this.corner = null; this.panning = false; this.render();
    });
    on('finishZone', () => {
      if (this.drawing?.length < 3) return;
      this.remember();
      const id = 'zone_'+Array.from(crypto.getRandomValues(new Uint8Array(10)), b => b.toString(16).padStart(2,'0')).join('');
      this.zones.push({id, name: `Zone ${this.zones.length+1}`, points: this.drawing});
      this.drawing = null; this.selected = id; this.render(); this.$('zoneName').focus(); this.$('zoneName').select();
    });
    on('undoCorner', () => { this.drawing?.pop(); this.render(); });
    on('cancelZone', () => { this.drawing = null; this.render(); });
    on('deleteZone', () => { this.remember(); this.zones = this.zones.filter(z => z.id !== this.selected); this.selected = ''; this.corner = null; this.render(); });
    on('clearZones', () => {
      if (!confirm('Clear all zones in this draft? You can undo this before saving.')) return;
      this.remember(); this.zones = []; this.selected = ''; this.corner = null; this.render();
    });
    on('deleteCorner', () => {
      const zone = this.zone(); if (!zone || zone.points.length <= 3 || this.corner === null) return;
      this.remember(); zone.points.splice(this.corner, 1); this.corner = null; this.render();
    });
    on('undoZone', () => this.historyStep(this.undo, this.redo));
    on('redoZone', () => this.historyStep(this.redo, this.undo));
    on('resetZoneLabel', () => { const zone = this.zone(); if (!zone) return; this.remember(); delete zone.label_position; this.render(); });
    on('makerPan', () => { this.panning = !this.panning; this.render(); });
    this.$('makerZones').onchange = () => { this.selected = this.$('makerZones').value; this.corner = null; this.render(); };
    this.$('zoneName').onchange = () => {
      const zone = this.zone(); if (!zone) return;
      this.remember(); zone.name = this.$('zoneName').value.trim(); this.render();
    };
    this.$('makerName').oninput = () => { this.dirty = true; };
    this.$('makerUpload').onchange = () => this.upload();
    this.$('makerZoom').onchange = () => { this.$('makerSurface').style.width = `${Number(this.$('makerZoom').value)*100}%`; };
    const surface = this.$('makerSvg');
    surface.addEventListener('click', event => {
      if (this.drawing && !this.loading && !this.panning && this.drawing.length < 40) {
        const p = this.point(event), prev = this.drawing.at(-1);
        if (!prev || p[0] !== prev[0] || p[1] !== prev[1]) this.drawing.push(p);
        this.render();
      }
    });
    surface.addEventListener('pointermove', event => {
      if (!this.drag || this.drag.pointer !== event.pointerId) return;
      const p = this.point(event);
      if (this.drag.kind === 'label') {
        const zone = this.zone(), next = [this.drag.origin[0]+p[0]-this.drag.start[0], this.drag.origin[1]+p[1]-this.drag.start[1]];
        if (this.inside(zone, next)) {
          zone.label_position = next;
          const label = surface.querySelector(`[data-label-zone="${zone.id}"]`);
          label.setAttribute('x',next[0]); label.setAttribute('y',next[1]);
          this.$('makerNotice').textContent = '';
        } else this.$('makerNotice').textContent = 'Keep the label inside its zone.';
        return;
      }
      this.zone().points[this.drag.index] = p;
      surface.querySelector('.maker-zone[data-selected=true]').setAttribute('points',this.zone().points.map(p=>p.join(',')).join(' '));
      const handle = surface.querySelector(`[data-corner="${this.drag.index}"]`);
      handle.setAttribute('cx',p[0]); handle.setAttribute('cy',p[1]);
    });
    const endDrag = event => {
      if (!this.drag) return;
      if (event.type === 'pointercancel') this.zones = this.drag.before;
      else this.fitLabels();
      if (event.type !== 'pointercancel' && JSON.stringify(this.zones) !== JSON.stringify(this.drag.before)) {
        this.undo.push(this.drag.before); this.redo = []; this.dirty = true;
      }
      this.drag = null; this.render();
    };
    surface.addEventListener('pointerup', endDrag);
    surface.addEventListener('pointercancel', endDrag);
    window.addEventListener('beforeunload', event => {
      if (this.dialog.open && (this.dirty || this.drawing?.length)) { event.preventDefault(); event.returnValue = ''; }
    });
  }
  zone() { return this.zones.find(z => z.id === this.selected); }
  inside(zone, [x,y]) {
    let hit = false;
    const points = zone.points;
    for (let i=0,j=points.length-1;i<points.length;j=i++) {
      const [ax,ay]=points[j], [bx,by]=points[i];
      if (Math.abs((x-ax)*(by-ay)-(y-ay)*(bx-ax))<1e-7 && x>=Math.min(ax,bx) && x<=Math.max(ax,bx) && y>=Math.min(ay,by) && y<=Math.max(ay,by)) return true;
      if ((ay>y)!==(by>y) && x<(bx-ax)*(y-ay)/(by-ay)+ax) hit=!hit;
    }
    return hit;
  }
  defaultLabel(zone) {
    const ys = [...new Set(zone.points.map(p=>p[1]))].sort((a,b)=>a-b);
    let best = -1, position = [...zone.points[0]];
    for (let i=1;i<ys.length;i++) {
      const y=(ys[i-1]+ys[i])/2, xs=[];
      zone.points.forEach((a,j) => {
        const b=zone.points[(j+1)%zone.points.length];
        if ((a[1]>y)!==(b[1]>y)) xs.push(a[0]+(y-a[1])*(b[0]-a[0])/(b[1]-a[1]));
      });
      xs.sort((a,b)=>a-b);
      for(let j=0;j+1<xs.length;j+=2) if(xs[j+1]-xs[j]>best) { best=xs[j+1]-xs[j]; position=[(xs[j]+xs[j+1])/2,y]; }
    }
    return position;
  }
  fitLabels() {
    for(const zone of this.zones) if(zone.label_position && !this.inside(zone,zone.label_position)) zone.label_position=this.defaultLabel(zone);
  }
  remember() { this.undo.push(structuredClone(this.zones)); if (this.undo.length > 80) this.undo.shift(); this.redo = []; this.dirty = true; }
  historyStep(from, to) {
    if (!from.length) return;
    to.push(structuredClone(this.zones)); this.zones = from.pop(); this.corner = null; this.dirty = true; this.render();
  }
  open(data) {
    this.close(); this.session = (this.session || 0)+1;
    this.data = structuredClone(data); this.zones = data.background_url ? data.rooms.map(r => ({id:r.id, name:r.name, points:structuredClone(r.points), ...(r.label_position ? {label_position:[...r.label_position]} : {})})) : [];
    this.selected = this.zones[0]?.id || ''; this.corner = null; this.drawing = null;
    this.undo = []; this.redo = []; this.dirty = false; this.loading = false; this.panning = false;
    this.image = data.background_url || ''; this.imageBase64 = null;
    this.$('makerName').value = data.background_url ? data.name : 'My floor plan';
    this.$('makerUpload').value = ''; this.$('makerNotice').textContent = '';
    this.$('makerZoom').value = '1'; this.$('makerSurface').style.width = '100%';
    this.$('makerSurface').style.aspectRatio = data.aspect_ratio || 10/7;
    this.render(); this.dialog.showModal();
  }
  close() {
    this.session = (this.session || 0)+1;
    this.dialog.close(); window.AdamMapArtwork.clear(this.$('makerImage')); this.$('makerSvg').replaceChildren();
    this.$('makerZones').replaceChildren(); this.$('makerUpload').value = ''; this.$('makerName').value = ''; this.$('zoneName').value = '';
    this.$('makerPlacement').textContent = ''; this.$('makerNotice').textContent = '';
    this.data = null; this.zones = []; this.imageBase64 = null; this.image = ''; this.dirty = false; this.drag = null;
    this.undo = []; this.redo = []; this.drawing = null;
  }
  cancel() {
    if (this.loading) return;
    if ((this.dirty || this.drawing?.length) && !confirm('Discard unsaved map changes?')) return;
    this.close();
  }
  point(event) {
    const r = this.$('makerSvg').getBoundingClientRect();
    return [Math.max(0,Math.min(1000,Math.round((event.clientX-r.left)/r.width*1000))), Math.max(0,Math.min(700,Math.round((event.clientY-r.top)/r.height*700)))];
  }
  async upload() {
    const file = this.$('makerUpload').files[0]; if (!file) return;
    const session = this.session;
    this.loading = true; this.render();
    let url;
    try {
      if (!['image/png','image/jpeg','image/webp'].includes(file.type) || file.size > 20*1024*1024) throw Error('Choose a PNG, JPEG or WebP picture no larger than 20 MiB.');
      url = URL.createObjectURL(file);
      const image = new Image(); image.src = url; await image.decode();
      if (image.naturalWidth > 8192 || image.naturalHeight > 8192 || image.naturalWidth*image.naturalHeight > 16000000) throw Error('Use an image up to 8192 pixels per side and 16 million pixels total.');
      const canvas = document.createElement('canvas'); canvas.width = image.naturalWidth; canvas.height = image.naturalHeight;
      canvas.getContext('2d').drawImage(image, 0, 0);
      const normalized = canvas.toDataURL('image/png');
      if (normalized.length > 20*1024*1024*4/3) throw Error('This image is too large after conversion. Resize it and try again.');
      if (session !== this.session) return;
      this.image = normalized; this.imageBase64 = normalized.split(',')[1]; this.dirty = true;
      this.$('makerSurface').style.aspectRatio = image.naturalWidth/image.naturalHeight;
      this.$('makerNotice').textContent = 'Picture ready. Draw zones over the areas you want to illuminate.';
    } catch (error) { if (session === this.session) this.$('makerNotice').textContent = error.message || 'Could not read this image.'; }
    finally { if (url) URL.revokeObjectURL(url); if (session === this.session) { this.loading = false; this.render(); } }
  }
  render() {
    this.fitLabels();
    const zone = this.zone(), drawing = this.drawing !== null;
    this.$('makerImage').hidden = !this.image;
    if (this.image) window.AdamMapArtwork.render(this.$('makerImage'), this.image);
    this.$('makerZones').replaceChildren(...this.zones.map(z => new Option(z.name || 'Unnamed zone', z.id)));
    this.$('makerZones').value = this.selected;
    this.$('zoneName').value = zone?.name || '';
    this.$('drawingActions').hidden = !drawing;
    this.$('cornerCount').textContent = `${this.drawing?.length || 0} / 40 corners`;
    this.$('makerHelp').textContent = !this.image ? 'Upload a layout picture to begin.' : drawing ? 'Click or tap each corner around the area, then choose Finish zone. Avoid crossing edges.' : 'Select a zone to rename it. Drag its corners, or focus a corner and use arrow keys. Tap a small + handle to add a corner.';
    if (this.panning) this.$('makerHelp').textContent = 'Pan is on: swipe or scroll to see more of the picture. Turn Pan off to draw or edit corners.';
    this.$('makerPan').textContent = this.panning ? 'Pan: On' : 'Pan: Off';
    this.$('makerPan').setAttribute('aria-pressed', String(this.panning));
    this.$('makerSvg').classList.toggle('panning', this.panning);
    this.$('makerSvg').style.touchAction = this.panning ? 'pan-x pan-y' : 'none';
    this.dialog.querySelectorAll('button,input,select').forEach(el => { el.disabled = this.loading; });
    const disable = (id, when) => { this.$(id).disabled = this.loading || when; };
    disable('saveMap', !this.image || !this.zones.length || drawing);
    disable('newZone', !this.image || drawing || this.zones.length >= 40);
    disable('clearZones', !this.zones.length || drawing);
    disable('makerZones', drawing); disable('zoneName', !zone || drawing); disable('deleteZone', !zone || drawing);
    disable('resetZoneLabel', !zone?.label_position || drawing);
    disable('deleteCorner', !zone || zone.points.length <= 3 || this.corner === null || drawing);
    disable('undoZone', !this.undo.length || drawing); disable('redoZone', !this.redo.length || drawing);
    disable('finishZone', !this.drawing || this.drawing.length < 3); disable('undoCorner', !this.drawing?.length);
    this.$('makerSvg').style.pointerEvents = this.loading ? 'none' : '';
    this.$('makerPlacement').textContent = 'Saving keeps marker coordinates and assigns them to the zone underneath. Markers outside all zones become unplaced. Draw your own outdoor zones on the picture.';
    this.renderSvg();
  }
  svg(tag, attrs, text) {
    const n = document.createElementNS('http://www.w3.org/2000/svg',tag);
    Object.entries(attrs).forEach(([k,v]) => n.setAttribute(k,v)); if (text) n.textContent = text; return n;
  }
  renderSvg() {
    const surface = this.$('makerSvg');
    const hadCornerFocus = document.activeElement?.dataset.corner !== undefined;
    const focusedLabel = document.activeElement?.dataset.labelZone;
    surface.replaceChildren();
    for (const zone of this.zones) {
      const polygon = this.svg('polygon', {points:zone.points.map(p=>p.join(',')).join(' '), class:'maker-zone', 'data-selected':zone.id===this.selected});
      polygon.onclick = () => { if (this.drawing === null && !this.drag) { this.selected = zone.id; this.corner = null; this.render(); } };
      surface.append(polygon);
      const [x,y] = zone.label_position || this.defaultLabel(zone);
      const label = this.svg('text', {x,y,class:'maker-label','data-label-zone':zone.id,'text-anchor':'middle','dominant-baseline':'central',tabindex:this.drawing===null?0:-1,role:'button','aria-label':`Move ${zone.name} label. Drag or use arrow keys.`}, zone.name);
      label.style.pointerEvents = this.drawing!==null || this.panning ? 'none' : 'auto';
      label.onpointerdown = event => {
        if(event.button!==0 || this.panning || this.loading || this.drawing!==null) return;
        event.preventDefault(); this.selected=zone.id; this.corner=null;
        this.drag={kind:'label',pointer:event.pointerId,before:structuredClone(this.zones),start:this.point(event),origin:[x,y]};
        surface.setPointerCapture(event.pointerId);
      };
      label.onfocus = () => { this.corner=null; this.$('deleteCorner').disabled=true; };
      label.onkeydown = event => {
        if(this.panning || this.loading || this.drawing!==null || !['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(event.key)) return;
        event.preventDefault(); const step=event.shiftKey?1:5;
        const next=[x+(event.key==='ArrowRight'?step:event.key==='ArrowLeft'?-step:0),y+(event.key==='ArrowDown'?step:event.key==='ArrowUp'?-step:0)];
        if(!this.inside(zone,next)) { this.$('makerNotice').textContent='Keep the label inside its zone.'; return; }
        this.remember(); this.selected=zone.id; zone.label_position=next; this.render();
      };
      surface.append(label);
    }
    for (const light of this.data?.devices || []) {
      if (!light.room_id || light.x < 0 || light.x > 1000 || light.y < 0 || light.y > 700) continue;
      const dot = this.svg('circle',{cx:light.x,cy:light.y,r:7,class:'maker-light'});
      dot.append(this.svg('title',{}, light.name)); surface.append(dot);
    }
    if (this.drawing !== null) {
      surface.append(this.svg('polyline', {points:this.drawing.map(p=>p.join(',')).join(' '), class:'maker-draft'}));
      for (const p of this.drawing) surface.append(this.svg('circle',{cx:p[0],cy:p[1],r:5,class:'maker-draft-point'}));
    } else {
      const zone = this.zone(); if (!zone) return;
      zone.points.forEach((p,i) => {
        const next = zone.points[(i+1)%zone.points.length];
        if (zone.points.length < 40 && !this.drag) {
          const add = this.svg('text', {x:(p[0]+next[0])/2,y:(p[1]+next[1])/2,tabindex:0,role:'button','aria-label':'Add corner after corner '+(i+1),class:'maker-add'}, '+');
          const insert = () => { this.remember(); zone.points.splice(i+1,0,[(p[0]+next[0])/2,(p[1]+next[1])/2]); this.corner = i+1; this.render(); };
          add.onclick = insert; add.onkeydown = e => { if (['Enter',' '].includes(e.key)) { e.preventDefault(); insert(); } };
          surface.append(add);
        }
        const handle = this.svg('circle', {cx:p[0],cy:p[1],r:8,tabindex:0,role:'button','aria-label':`Corner ${i+1}. Arrow keys move; Shift for fine movement.`,class:'maker-handle','data-corner':i,'data-selected':this.corner===i});
        handle.onpointerdown = event => {
          if (event.button !== 0 || this.panning) return;
          event.preventDefault(); this.corner = i;
          this.drag = {index:i,pointer:event.pointerId,before:structuredClone(this.zones)};
          surface.setPointerCapture(event.pointerId);
          // Keep the touched node alive until pointerup; replacing it mid-gesture
          // can cancel touch capture and turn a corner move into page scrolling.
          handle.setAttribute('data-selected','true');
          surface.querySelectorAll('.maker-add').forEach(n => { n.style.visibility = 'hidden'; });
        };
        handle.onfocus = () => { this.corner = i; this.$('deleteCorner').disabled = zone.points.length <= 3; };
        handle.onkeydown = event => {
          if (!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(event.key)) return;
          event.preventDefault(); this.remember(); const step = event.shiftKey ? 1 : 5;
          p[0] = Math.max(0,Math.min(1000,p[0]+(event.key==='ArrowRight'?step:event.key==='ArrowLeft'?-step:0)));
          p[1] = Math.max(0,Math.min(700,p[1]+(event.key==='ArrowDown'?step:event.key==='ArrowUp'?-step:0)));
          this.render();
        };
        surface.append(handle);
      });
      if (hadCornerFocus && this.corner !== null && !this.drag) surface.querySelector(`[data-corner="${this.corner}"]`)?.focus({preventScroll:true});
      if (focusedLabel && !this.drag) surface.querySelector(`[data-label-zone="${focusedLabel}"]`)?.focus({preventScroll:true});
    }
  }
  async save() {
    if (this.loading || this.drawing !== null) return;
    const session = this.session;
    this.loading = true; this.render(); this.$('makerNotice').textContent = 'Saving map…';
    const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 60000);
    try {
      const result = await this.api('/api/map/layout', {method:'PUT',headers:{'Content-Type':'application/json'},signal:controller.signal,
        body:JSON.stringify({version:this.data.version,name:this.$('makerName').value,rooms:this.zones,image_base64:this.imageBase64})});
      if (session !== this.session) return;
      this.close(); await this.saved(result);
    } catch (error) {
      if (session === this.session) this.$('makerNotice').textContent = error.name === 'AbortError' ? 'Save timed out. Cancel and reopen Map maker to check whether it was saved.' : error.message;
    } finally { clearTimeout(timeout); if (session === this.session) { this.loading = false; this.render(); } }
  }
};
