// npm ci --ignore-scripts; npm run build. All runtime files are self-hosted.
import {build} from 'esbuild';
import {readFile, writeFile, mkdir, copyFile, readdir} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
import {createHash} from 'node:crypto';
const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here,'../..'), out = path.join(root,'headend/web/dist/wake');
await mkdir(out,{recursive:true});
const tflite = path.join(here,'node_modules/@tensorflow/tfjs-tflite');
await build({entryPoints:[path.join(here,'worker.js')],bundle:true,format:'iife',platform:'browser',target:'safari15',minify:true,
  outfile:path.join(out,'worker.js'),legalComments:'linked',plugins:[{name:'local-tflite',setup(b){
    b.onResolve({filter:/^@tensorflow\/tfjs-tflite$/},()=>({path:path.join(tflite,'dist/tf-tflite.fesm.js')}));
    b.onLoad({filter:/tf-tflite\.fesm\.js$/},async({path:p})=>{
      const text=await readFile(p,'utf8');
      // Suppress upstream's eager import-time probe at an empty URL. Explicit
      // loading uses our local directory after setWasmPath, including Safari.
      if (text.split('.load(!0);').length !== 2) throw Error('Upstream loader changed');
      return {contents:text.replace('.load(!0);',';'),loader:'js',resolveDir:path.dirname(p)};
    });
  }}]});
for(const name of await readdir(path.join(tflite,'wasm'))) {
  if (/^tflite_web_api_cc(?:_simd)?\.(js|wasm)$/.test(name)) await copyFile(path.join(tflite,'wasm',name),path.join(out,name));
}
await copyFile(path.join(root,'firmware/main/wake_model.tflite'),path.join(out,'hey-adam.tflite'));
const manifest=JSON.parse(await readFile(path.join(root,'firmware/main/wake_model.json'),'utf8'));
manifest.model='hey-adam.tflite';
await writeFile(path.join(out,'model.json'),JSON.stringify(manifest,null,2)+'\n');
const notices = [await readFile(path.join(root,'THIRD_PARTY_NOTICES.md'),'utf8')];
for(const name of ['uww.js/LICENSE','uww.js/NOTICE']) notices.push(await readFile(path.join(here,'node_modules',name),'utf8'));
notices.push(await readFile(path.join(root,'vendor/wake/micro_speech_features/LICENSE'),'utf8'));
await writeFile(path.join(out,'LICENSES.txt'),notices.join('\n\n'));
const hashes={};
for(const name of (await readdir(out)).filter(x=>x!=='SHA256.json').sort()) hashes[name]=createHash('sha256').update(await readFile(path.join(out,name))).digest('hex');
await writeFile(path.join(out,'SHA256.json'),JSON.stringify(hashes,null,2)+'\n');
console.log('Built local wake runtime:',Object.keys(hashes).length,'files');
