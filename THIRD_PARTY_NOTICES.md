# Third-party notices

Original ADAM code is licensed under the GNU General Public License v3.0 or
later (`GPL-3.0-or-later`); see [LICENSE](LICENSE). Included upstream material
retains the notices and terms supplied with that material.

| Material | Included license / provenance |
| --- | --- |
| Waveshare board samples and ST77916 LCD driver | [Apache-2.0](vendor/LICENSE); [source tree](vendor/waveshare-tree.json) at commit `8ead4a96bf3a278fc4ebd8ef4768657e17fa2880` (with local QSPI modifications noted in source) |
| Espressif ES7210 reference | Apache-2.0 SPDX header in [source](vendor/espressif/es7210-native.c) |
| Espressif SPD2010 display driver from Waveshare | Apache-2.0 SPDX headers; [pinned provenance](vendor/waveshare-146/README.md) |
| micro_wake_word embedded runner | [GPL-3.0](vendor/wake/micro_wake_word/LICENSE.md) |
| optional-bare (`esphome/core/optional.h`) | MIT (Copyright 2017 Martin Moene; header in [source](vendor/wake/micro_wake_word/include/esphome/core/optional.h)) |
| micro_speech_features (TensorFlow Micro frontend) | [Apache-2.0](vendor/wake/micro_speech_features/LICENSE) (Copyright TensorFlow Authors, individual headers retained) |
| Browser wake frontend (`uww.js` 0.2.1, pymicro-features 2.0.2 WASM) | MIT wrapper; Apache-2.0 TensorFlow frontend and BSD-3-Clause KissFFT; [included licenses](headend/web/dist/wake/LICENSES.txt), [build source and pinned dependencies](tools/wake-browser/) |
| Browser TensorFlow.js/TFLite runtime | Apache-2.0; copyright Google LLC / TensorFlow Authors; [included licenses](headend/web/dist/wake/LICENSES.txt), version and integrity pins in `tools/wake-browser/package-lock.json` |
| KissFFT (`vendor/wake/micro_speech_features/src/kiss_fft*`) | BSD-3-Clause (Copyright 2003–2010 Mark Borgerding; header in [kiss_fft.c](vendor/wake/micro_speech_features/src/kiss_fft.c)) |
| Hey Jarvis reference wake model | [Apache-2.0](vendor/wake/micro_wake_models/LICENSE); [pinned wake sources](vendor/wake/sources.json) |
| Embedded **Hey Adam** pilot wake model (`hey_adam-20261030-c60f0456`) | **Noncommercial personal/research use only** — trained with `microWakeWord` / `piper-sample-generator` using datasets that include noncommercial terms (`mchl914/fma_xsmall`, `agkphysics/AudioSet`, `MIT_environmental_impulse_responses`, `LibriTTS-R`); see [pilot notes](docs/HEY_ADAM_PILOT.md) and [manifest](firmware/main/wake_model.json) |
| Browser **Hey Adam** trial (`hey-adam-cadence-128-2212dfcc`) | **Noncommercial personal/research use only** — fine-tuned from the pilot above with additional Cadence samples and local examples. The pilot training-data restrictions still apply. See the [kiosk manifest](headend/web/dist/wake/model.json). |
| Wake training reference files (`mixednet.py`, `model_train_eval.py`) | [Apache-2.0](training/hey_adam/upstream/micro-wake-word-LICENSE) (Copyright Google Research Authors & Kevin Ahrendt); [source revisions](training/hey_adam/sources.json) |
| Piper sample generator references | [MIT](training/hey_adam/upstream/piper-sample-generator-LICENSE.md) |
| Basic English / Kristin voice (downloaded separately) | [Voice attribution and terms](headend/voice-licenses/basic-english.txt); [model manifest](headend/voice-models.json) |

## Additional notes

- **Intercom dependencies (downloaded separately):** ESP-SR 2.5.5 supplies
  on-device acoustic echo cancellation and carries the **Espressif MIT License**,
  which grants use on Espressif products. Its API headers also contain Apache-2.0
  notices. Preserve the managed component's `LICENSE` when distributing it.
  `esp_websocket_client` 1.8.0 is Apache-2.0. Their dependencies and hashes are
  pinned in `firmware/dependencies.lock`; these downloaded libraries are not
  committed to this repository.

- **Optional camera worker:** MediaPipe 0.10.18 and its Google-provided gesture
  model are downloaded separately when building `deploy/pi5/Dockerfile.camera`.
  MediaPipe is Apache-2.0; see its [upstream license](https://github.com/google-ai-edge/mediapipe/blob/master/LICENSE).
  Model source, version, and SHA-256 are documented in [Cameras](docs/CAMERAS.md).
  PyAV, OpenCV, and other installed dependencies retain their upstream terms.

- **Pre-trained wake-word weights:** The firmware embeds `firmware/main/wake_model.tflite`
  (duplicated in `training/hey_adam/export/hey_adam.tflite`), alongside a locally
  synthesized chime (`firmware/main/listen_cue.pcm`). Because the upstream
  negative-feature recipe includes Free Music Archive (`fma_xsmall`) audio under
  Creative Commons NonCommercial licenses, commercial deployments must replace
  the embedded `.tflite` model with a cleanly licensed model (for example, the
  Apache-2.0 `hey_jarvis.tflite` preserved under `vendor/wake/micro_wake_models/`
  via `python tools/install_wake_model.py`).
- **External dependencies:** Installed Python packages and ESP-IDF managed
  components are not committed; they retain their respective upstream licenses,
  including the GPL-3.0 `piper-tts` runtime. Exact versions are pinned in
  `headend/requirements-lock.txt` and `firmware/dependencies.lock`. Larger speech
  recognition, voice, and conversation weights are downloaded separately at setup.
- **Vendor modifications:** `vendor/ESP-IDF/ESP32-S3-Touch-LCD-1.85C-Test/main/LCD_Driver/esp_lcd_st77916/esp_lcd_st77916.c`
  contains local QSPI axis-swap and transfer-error fixes; see its file header and
  [development history](docs/DEVELOPMENT_HISTORY.md).
