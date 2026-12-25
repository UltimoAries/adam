// Seasonal kiosk decoration. Only this temporary, non-interactive SVG enters the frame.
'use strict';
(() => {
  const choice = new URLSearchParams(location.search).get('christmas');
  const enabled = choice === 'classic' || (choice === null && new Date().getMonth() === 11);
  if (!enabled) return;
  const frame = document.getElementById('map');
  const colors = ['#ff303f', '#ffba26', '#33e88b', '#469aff', '#ff578c'];

  function symbols() {
    const gradients = colors.map((color, i) => `
      <radialGradient id="xmas-halo-${i}">
        <stop stop-color="${color}" stop-opacity=".83"/>
        <stop offset=".32" stop-color="${color}" stop-opacity=".42"/>
        <stop offset="1" stop-color="${color}" stop-opacity="0"/>
      </radialGradient>
      <radialGradient id="xmas-glass-${i}" cx=".35" cy=".32" r=".7">
        <stop stop-color="#fffde8"/><stop offset=".32" stop-color="${color}"/>
        <stop offset=".88" stop-color="${color}"/><stop offset="1" stop-color="#fff7d9"/>
      </radialGradient>`).join('');
    return `<defs>${gradients}
      <g id="xmas-bulb">
        <path d="M-3 0H3V5H-3Z" fill="#14372b" stroke="#0b251d"/>
        <path d="M-2 1H2M-2 3H2" stroke="#74967a" stroke-width=".7"/>
        <path d="M-3 5Q-6 10-1 17Q0 18 1 17Q6 10 3 5Z" stroke="#fff6dc" stroke-width=".65"/>
        <path d="M-2 7Q-3 9-1 13" fill="none" stroke="#fff" stroke-width="1.25" stroke-linecap="round"/>
      </g>
    </defs>`;
  }

  function strand(length, side, blocked) {
    // Each scallop and its sockets share the same quadratic curve.
    const spans = Math.max(1, Math.round(length / 190));
    const step = length / spans, sag = side % 2 ? 8 : 12;
    let path = 'M0 3', bulbs = '';
    for (let j = 0; j < spans; j++) {
      path += `q${step/2} ${sag} ${step} 0`;
      for (let k = 0; k < 5; k++) {
        const t = (k + .5) / 5, x = step * (j+t), y = 3 + 2*sag*t*(1-t);
        if (side % 2 && (x < 28 || x > length-28)) continue;
        if (blocked(x, y+10)) continue;
        const i = (k+side) % colors.length, tilt = [12,-13,5,-10,16][k];
        bulbs += `<g transform="translate(${x} ${y}) rotate(${tilt})">
          <circle cy="10" r="23" fill="url(#xmas-halo-${i})"/>
          <use href="#xmas-bulb" fill="url(#xmas-glass-${i})"/>
        </g>`;
      }
    }
    return `<path d="${path}" fill="none" stroke="#163c31" stroke-width="2.6"/>
      <path d="${path}" fill="none" stroke="white" stroke-opacity=".35" stroke-width=".65"/>${bulbs}`;
  }

  function decorate() {
    const doc = frame.contentDocument, surface = doc?.getElementById('floorSurface');
    if (!surface || !doc.body.classList.contains('kiosk-map') || doc.getElementById('kioskChristmas')) return;
    const layer = doc.createElementNS('http://www.w3.org/2000/svg', 'svg');
    layer.id = 'kioskChristmas';
    layer.setAttribute('aria-hidden','true');
    layer.setAttribute('focusable','false');
    layer.setAttribute('inert','');
    layer.style.cssText = 'position:absolute;inset:0;z-index:1;pointer-events:none;user-select:none;overflow:hidden';
    surface.append(layer);
    // The iframe can finish loading before its asynchronous layout is visible.
    // Let the frame own the observer, including its lifetime on sign-out.
    const observer = new doc.defaultView.ResizeObserver(([{contentRect}]) => {
      if (!contentRect.width || !contentRect.height) return;
      const width = 1040, height = Math.round(width * contentRect.height / contentRect.width);
      if (layer.viewBox.baseVal.height === height) return;
      layer.setAttribute('viewBox', `0 0 ${width} ${height}`);
      layer.setAttribute('preserveAspectRatio','none');
      // The marker buttons already paint above the layer. Leave room for text
      // drawn in the underlying floor plan as well, regardless of its layout.
      const rect = surface.getBoundingClientRect();
      const labels = Array.from(surface.querySelectorAll('.room-label'), el => el.getBoundingClientRect());
      function blocked(x,y) {
        if (x < 133 && y < 112) return true; // Santa hat
        const px = rect.left + x * rect.width / width, py = rect.top + y * rect.height / height;
        const margin = 12 * rect.width / width;
        return labels.some(r => r.width && px > r.left-margin && px < r.right+margin &&
          py > r.top-margin && py < r.bottom+margin);
      }
      layer.innerHTML = symbols() + `
        <image href="/assets/kiosk-garland.svg" x="${width-292}" width="292" height="229" style="filter:drop-shadow(0 3px 3px #0009)"/>
        ${strand(width,0,blocked)}
        <g transform="translate(${width} 0) rotate(90)">${strand(height,1,(x,y) => blocked(width-y,x))}</g>
        <g transform="translate(${width} ${height}) rotate(180)">${strand(width,2,(x,y) => blocked(width-x,height-y))}</g>
        <g transform="translate(0 ${height}) rotate(270)">${strand(height,3,(x,y) => blocked(y,height-x))}</g>
        <image href="/assets/kiosk-santa.svg" x="2" y="1" width="162" height="125" style="filter:drop-shadow(0 4px 4px #0009)"/>`;
    });
    observer.observe(surface);
  }
  frame.addEventListener('load', decorate);
  decorate();
})();
