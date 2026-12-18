// Browser-local inference with the firmware's exact model and integer scaling.
import {MicroFrontend} from 'uww.js';
import {loadTFLiteModel, setWasmPath} from '@tensorflow/tfjs-tflite';

const HASH = 'c60f04560e1dadad6ef907552c5a7b2af34171faadd79016c50319f51058d902';
let frontend, model, modelBytes, input, output, stride = 0, history = [], ready = false;
async function initializeModel() {
  ready = false;
  model = await loadTFLiteModel(modelBytes.slice(0), {numThreads: 1});
  const inputs = model.modelRunner.getInputs(), outputs = model.modelRunner.getOutputs();
  if (inputs.length !== 1 || outputs.length !== 1 || inputs[0].dataType !== 'int8' || outputs[0].dataType !== 'uint8') throw Error('Unexpected wake model tensors');
  input = inputs[0]; output = outputs[0];
  if (input.data().length % 40 || output.data().length !== 1) throw Error('Unexpected wake model shape');
  stride = 0; history = [0,0,0,0,0]; ready = true;
  postMessage({type:'ready'});
}
onmessage = async ({data}) => {
  try {
    if (data.type === 'init') {
      setWasmPath(new URL('./', location.href).href);
      const response = await fetch(new URL('hey-adam.tflite', location.href));
      if (!response.ok) throw Error('Wake model unavailable');
      modelBytes = await response.arrayBuffer();
      const hash = [...new Uint8Array(await crypto.subtle.digest('SHA-256', modelBytes))].map(x=>x.toString(16).padStart(2,'0')).join('');
      if (hash !== HASH) throw Error('Wake model checksum mismatch');
      frontend = new MicroFrontend(); await frontend.load(16000); await initializeModel();
    } else if (data.type === 'audio' && ready) {
      let detected = false, probability = 0, features = 0, featureMax = 0, inferences = 0;
      const started = performance.now();
      for (const row of frontend.process(data.pcm)) {
        features++;featureMax=Math.max(featureMax,...row);
        const tensor = input.data();
        for (let i=0;i<40;i++) {
          // Frontend floats are raw uint16 / 25.6. Match wake.cpp integer rounding.
          const raw = Math.round(row[i]*25.6);
          tensor[stride*40+i] = Math.max(-128,Math.min(127,Math.floor((raw*256+333)/666)-128));
        }
        if (++stride*40 === tensor.length) {
          stride = 0;
          if (!model.modelRunner.infer()) throw Error('Wake inference failed');
          inferences++;
          // Streaming resource-variable allocation can relocate tensors at Invoke.
          // Refresh both descriptors; cached output descriptors can read stale zeroes.
          input=model.modelRunner.getInputs()[0];output=model.modelRunner.getOutputs()[0];
          history.shift(); history.push(output.data()[0]);
          probability = history.reduce((a,b)=>a+b,0)/(255*5);
          if (probability > .97) { detected = true; ready = false; break; }
        }
      }
      postMessage({type:'result', detected, probability, features, featureMax, inferences, milliseconds:performance.now()-started});
    }
  } catch (error) { ready = false; postMessage({type:'error',message:error.message}); }
};
