// Deterministic pixel cases for the browser's automatic artwork treatment.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const context = {window:{}};
vm.runInNewContext(fs.readFileSync('headend/web/dist/map-artwork.js','utf8'),context);
const clean = context.window.AdamMapArtwork.clearWhiteBorder;
const image = {width:7,height:7,data:new Uint8ClampedArray(7*7*4).fill(255)};
const set = (x,y,rgba) => image.data.set(rgba,(y*7+x)*4);
const get = (x,y) => Array.from(image.data.slice((y*7+x)*4,(y*7+x)*4+4));
for(let i=1;i<6;i++){set(i,1,[20,30,40,255]);set(i,5,[20,30,40,255]);set(1,i,[20,30,40,255]);set(5,i,[20,30,40,255]);}
set(0,0,[240,242,241,255]); // near-white exterior
set(6,6,[0,0,0,0]);       // existing transparency stays transparent
set(3,0,[255,240,120,255]); // a colored feature touching the border survives
assert.equal(clean(image),22);
assert.equal(get(0,0)[3],0);
assert.equal(get(6,6)[3],0);
assert.deepEqual(get(3,0),[255,240,120,255]);
assert.deepEqual(get(3,3),[255,255,255,255]); // enclosed white is preserved
assert.deepEqual(get(1,1),[20,30,40,255]);
assert.equal(clean(image),0); // idempotent
assert.equal(clean({width:1,height:1,data:new Uint8ClampedArray([255,255,255,255])}),1);
console.log('Artwork pixel checks passed: edge whites, enclosed whites, colors, existing alpha, idempotence.');
