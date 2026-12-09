'use strict';
(() => {
  const renders = new WeakMap();

  // Remove only neutral white connected to an image edge. Enclosed white
  // fixtures, labels and floor details remain intact, as do colored pixels.
  function clearWhiteBorder({data, width, height}) {
    const count = width*height;
    const seen = new Uint8Array(count), queue = new Uint32Array(count);
    let head = 0, tail = 0, removed = 0;
    const visit = index => {
      if (seen[index]) return;
      seen[index] = 1;
      const p = index*4, low = Math.min(data[p],data[p+1],data[p+2]), high = Math.max(data[p],data[p+1],data[p+2]);
      if (data[p+3] === 0 || (low >= 235 && high-low <= 20)) queue[tail++] = index;
    };
    for (let x=0; x<width; x++) { visit(x); visit((height-1)*width+x); }
    for (let y=1; y<height-1; y++) { visit(y*width); visit(y*width+width-1); }
    while (head < tail) {
      const index = queue[head++], x = index%width;
      if (data[index*4+3]) { data[index*4+3] = 0; removed++; }
      if (x) visit(index-1);
      if (x < width-1) visit(index+1);
      if (index >= width) visit(index-width);
      if (index < count-width) visit(index+width);
    }
    return removed;
  }

  function clear(target) {
    const previous = renders.get(target);
    renders.delete(target);
    if (previous?.url) URL.revokeObjectURL(previous.url);
    target.removeAttribute('src');
    delete target.dataset.artworkReady;
  }

  async function render(target, source) {
    if (renders.get(target)?.source === source) return;
    clear(target);
    const request = {source}; renders.set(target, request);
    try {
      const original = new Image(); original.src = source;
      await original.decode();
      if (renders.get(target) !== request) return;
      const width = original.naturalWidth, height = original.naturalHeight;
      // New uploads are bounded to this size; leave larger legacy artwork alone.
      if (width*height > 16000000) { target.src = source; target.dataset.artworkReady = 'original'; return; }
      const canvas = document.createElement('canvas'); canvas.width = width; canvas.height = height;
      const context = canvas.getContext('2d', {willReadFrequently:true});
      context.drawImage(original,0,0);
      const pixels = context.getImageData(0,0,width,height);
      const removed = clearWhiteBorder(pixels);
      if (removed) {
        context.putImageData(pixels,0,0);
        const blob = await new Promise(resolve => canvas.toBlob(resolve,'image/png'));
        if (renders.get(target) !== request) return;
        if (!blob) throw Error('Could not prepare map artwork');
        request.url = URL.createObjectURL(blob); target.src = request.url;
      } else target.src = source;
      await target.decode();
      if (renders.get(target) === request) target.dataset.artworkReady = 'true';
    } catch {
      // Keep the original usable if the browser cannot process it. Existing
      // image error handlers report actual download/decode failures.
      if (renders.get(target) === request) { target.src = source; target.dataset.artworkReady = 'original'; }
    }
  }

  window.AdamMapArtwork = {render, clear, clearWhiteBorder};
})();
