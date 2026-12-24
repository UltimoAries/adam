# Browser Hey Adam runtime

Build from this directory with `npm ci --ignore-scripts` and `npm run build`.
The generated assets are checked into `headend/web/dist/wake` for offline LAN
deployment. Do not edit the generated bundle. See `docs/KIOSK_VOICE.md` for behavior
and real browser validation commands.

Sources: [uww.js](https://github.com/skateman/uww.js),
[TensorFlow.js TFLite](https://github.com/tensorflow/tfjs/tree/master/tfjs-tflite).
Versions and registry integrity hashes are pinned in `package-lock.json`.
The embedded MicroFrontend WASM comes from uww.js 0.2.1 and was built from
pymicro-features 2.0.2; its 30 ms window, 10 ms step, 40 bins, PCAN, noise reduction,
and logarithm settings match the existing firmware frontend. We convert its
raw/25.6 output back to raw integers and apply the firmware's rounding exactly.

The maintained worker uses the pinned TFLite modelRunner interface. Tensor
descriptors must be refreshed after each invoke: initial resource-variable
allocation can move their storage. Terminate and recreate the worker to reset
streaming state; the upstream generic model API does not expose a reliable reset.
Threaded WASM is not used (no cross-origin-isolation requirement on the kiosk).

The browser model and manifest in `headend/web/dist/wake` are build inputs.
To switch checkpoints, replace `hey-adam.tflite` and `model.json` together and
rebuild. The build checks the model digest and streaming settings, pins the
digest in the worker, includes licenses, and writes `SHA256.json`. Speaker
firmware retains its own weights. Preserve the noncommercial training-data notice.
