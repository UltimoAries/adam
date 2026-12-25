# iPad voice kiosk

`/kiosk` combines the current saved map with tap-to-talk, optional local **Hey
Adam** detection, and Piper replies played in the browser. Compact voice controls
sit above the map. The kiosk is trialing `hey-adam-cadence-128-2212dfcc`.
It keeps the ESP32's 0.97 threshold and five-inference average. The speaker
model is independent. Reload Safari and tap **Enable Hey Adam** after a model
change. All browsers using this kiosk share its wake model.

## Use

1. Open `/kiosk` and sign in with a regular administrator account. A map-only wall
   session cannot use voice commands; sign out of wall mode first. Controller and
   Viewer sessions cannot use the voice API. Regular sessions expire after 12 hours
   unless an administrator enables **Users & access → Manage → Stay signed in**
   for the kiosk account. That setting removes server-side automatic expiry for
   current valid and future regular sessions without changing the account's role.
   The browser cookie is renewed for one year by the kiosk's existing status
   heartbeat. Explicit sign-out, session revocation, account disable/role changes,
   and password changes still end access. Browser data removal requires sign-in
   again. Turning the setting off restores a 12-hour limit for active sessions.
2. Open the trusted HTTPS kiosk address. Tap **Tap to speak**, allow microphone
   access, and speak. Pause for about 0.9 seconds or tap **Finish speaking**.
3. ADAM transcribes through its configured STT route and uses the existing bounded
   command handlers. The transcript and reply appear on screen; the reply plays
   on the iPad. **Play reply** is available if Safari pauses automatic playback.
4. Optionally choose a speaker under Voice options for timer and room context.
   Timers ring on that physical speaker. Replies still play in the browser.
5. Keep the page visible. Guided Access with Display Auto-Lock set to Never is
   recommended. **Keep screen awake** requests a browser wake lock where supported.
6. Tap **Enable Hey Adam**, allow microphone access, then say **Hey Adam** followed
   by your command. The button switches wake mode off again. Enable it again after
   switching apps, locking the screen, reloading, or an audio/network interruption.

The kiosk automatically fades to black after **2½ minutes** without interaction.
Touches and keyboard activity on both the toolbar and embedded map restart the
timer. **Voice options → Darken screen** starts it immediately. The first tap
wakes the display only; a subsequent tap can control a light. An enabled **Hey
Adam** detector continues listening while the page is black and reveals the map
when it detects the wake phrase. Recording, pending commands, and spoken replies
keep the screen visible. Session expiry clears the screensaver and shows sign-in.
This is a black webpage overlay, not iPad locking or hardware brightness control;
keep Guided Access/Auto-Lock configured as above. Actually backgrounding Safari
still disables microphone listening.

Wake audio stays on the iPad until detection. A bounded two-second local pre-roll
preserves the wake phrase and command start; the same microphone stream continues
into command capture. Wake inference stops during capture, processing, and reply
playback, and rearms after a 1.2-second cooldown. Each rearm starts a fresh worker
and interpreter, clearing all streaming resource variables. No wake audio is
uploaded continuously. The voice permission and command authorization rules below
apply equally to both modes.

Capture uses an AudioWorklet with streaming resampling to 16 kHz mono PCM,
bounded at 15 seconds. Silence ends a recording only after detected speech;
six seconds without speech cancels it. Cancel, navigation, backgrounding, or
disconnecting the microphone discards an unsent recording. Playback and capture
do not run together. A locked or backgrounded iPad is not an always-on listener.

## Map and camera pages

The kiosk keeps voice controls above **Map** and **Cameras** tabs. Swipe left on
the map to view cameras, or right on video to return to the map. The tab buttons
and arrow keys provide the same navigation. A swipe starting on a light marker
does not operate the light. The first touch on the dark screensaver only wakes it.

When opened in December by the tablet's local calendar, `/kiosk` frames the
map with colored lights, a Santa hat and evergreen garland. Reload the page
after a deployment or a change of month. Use `/kiosk?christmas=off` for the
plain map or `/kiosk?christmas=classic` to show the decorations year-round.
The choice applies only to that URL. The artwork sits behind the light
buttons, ignores taps and swipes, and leaves the saved floor plan and marker
positions unchanged. The camera page, standalone map and wall display keep
their usual appearance.

Camera cards start with a lower-resolution stream. **Enlarge** selects the main
stream and hides the other cards; **Back to overview** restores the overview.
Video is always muted, so it cannot compete with wake detection or spoken replies.
Streams stop on the map page, while the screensaver is dark, when the browser is
backgrounded, and at sign-out. Returning to visible camera content reconnects.
Failed streams use bounded reconnect attempts, followed by a **Retry video** button.

Configure up to four cameras in the private, git-ignored file
`headend/data/kiosk-cameras.json` on the head-end. Example (replace the neutral
address and stream names locally):

```json
{
  "frigate_url": "http://192.168.1.50:5000",
  "cameras": [
    {"id": "front-door", "name": "Front doorbell",
     "stream": "doorbell_sub", "detail_stream": "doorbell"}
  ]
}
```

The URL must be a private LAN IPv4 HTTP(S) origin without credentials, query, or
path. Use Frigate's trusted internal API on the LAN; its address is never sent to
the browser. Existing Frigate stream names are required. No Frigate recording,
detection, audio, or camera settings are changed. Reload the kiosk after editing
the file to refresh its camera list. Missing/invalid configuration leaves cameras
unavailable and the map/voice features operational.

`GET /api/kiosk/cameras` exposes only camera IDs, names, and whether an enlarged
stream exists. The same-origin WebSocket route
`/api/kiosk/cameras/{id}/stream?quality=overview|detail` requires a regular admin
session and matching Origin. It relays only the configured video stream through
ADAM's existing HTTPS proxy. Login validity and configuration are checked every
five seconds. Viewer, Controller, and wall sessions cannot view kiosk cameras.
The relay allows four connections per login and eight globally, rejects upstream
redirects, and never forwards browser messages or upstream error details.

Playback uses H.264 fragmented MP4 through MediaSource or ManagedMediaSource.
Modern Safari and Chrome are supported; unsupported browsers show an explanatory
message. Safari remote playback is disabled to support ManagedMediaSource.
The Pi forwards compressed video without transcoding or storing it. There is no
camera audio, two-way talk, recording playback, or additional camera archive here.

The isolated browser check decodes synthetic video, swipes from a light marker,
enlarges video, and verifies cleanup on navigation, sleep, backgrounding, and logout:

```powershell
.\headend\.venv\Scripts\python.exe -m unittest headend.test_kiosk_cameras -q
.\headend\.venv\Scripts\python.exe tools/check_kiosk_cameras_browser.py
```

For an authorized live-stream check, set `ADAM_KIOSK_CAMERA_CONFIG` to a private
configuration file before running that browser check. Map actions remain isolated
fixtures. Screenshots and results are saved only under ignored `artifacts/`.

## HTTPS on the Pi

The optional Caddy overlay adds `https://<headend-lan-ip>:8443/kiosk`. It binds
only the configured LAN IP. The existing firmware HTTP service on port 8765
continues without redirects. The proxy connects from loopback, which Uvicorn
trusts for forwarded scheme information; secure browser cookies use HTTPS.
Do not widen trusted proxy addresses to `*`.

From `~/adam/deploy/pi5`, add `-f compose.kiosk.yaml` alongside the Compose files
already used by the installation (include the camera overlay where enabled):

```sh
sudo docker compose -f compose.yaml -f compose.llm.yaml -f compose.camera.yaml -f compose.kiosk.yaml up -d --no-deps kiosk-https
sudo docker compose -f compose.yaml -f compose.kiosk.yaml cp kiosk-https:/data/caddy/pki/authorities/local/root.crt ../../headend/data/kiosk-ca.crt
sudo chmod 644 ../../headend/data/kiosk-ca.crt
```

Only the **public root certificate** is copied into the head-end data directory.
The CA private keys stay in the private `kiosk-tls` Docker volume. Keep that volume
across container updates so the iPad's trust does not need to change. Do not
publish the volume or commit certificates/private keys to source control.

On the iPad, open the HTTP `/kiosk` page **in Safari** and tap **Install iPad
certificate profile**, then **Allow**. The `ADAM-Kiosk.mobileconfig` download uses
Apple's profile MIME type and contains only the existing public root certificate.
It does not enroll the iPad in device management or change the CA. If Safari saves
the file instead of showing a profile prompt, open it from Downloads first.
Install **ADAM Kiosk Certificate** in Settings (Profile Downloaded / General →
VPN & Device Management), then enable its trust in **General → About → Certificate
Trust Settings**. Open **HTTPS kiosk** and allow the microphone. Certificate
installation and trust must be completed on the iPad; bypassing a browser
certificate warning is not a substitute. Caddy calls its local root
**Caddy Local Authority** by default. Use the root from this ADAM deployment.

References: [browser microphone requirements](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia),
[Caddy local HTTPS](https://caddyserver.com/docs/automatic-https#local-https),
[Apple certificate trust](https://support.apple.com/en-us/102390).

## Command isolation and failure behavior

The kiosk requests early playback with `X-Kiosk-Early-Audio: 1`. For a conversational
reply using local Piper, the command status reports `part_count` as complete sentences
become available. Each zero-based `/audio?part=N` returns a session-scoped mono WAV.
Safari queues these in order. Hey Adam can listen again 1.2 seconds after the reply
finishes and the last queued audio ends. Timers and device commands use a single WAV.
After a reload or audio interruption, tap **Play reply** to hear the completed answer.

- `/api/kiosk/commands/{request_id}` accepts only authenticated, bounded PCM WAV
  uploads. IDs are persisted before recognition. Repeating an ID returns the
  existing result; different audio or context with that ID is rejected.
- Direct command results and reply audio belong to the initiating login session. Logout,
  password changes, session revocation, and role changes remove that access. The
  session is checked again after transcription, before dispatch.
- The administrator Home transcript history includes kiosk transcripts and text
  replies, labeled **Tablet / browser**, across administrator login sessions.
  Previously saved commands remain visible after restart within the latest 100
  combined voice sessions. This history exposes no login identifiers or audio.
- The server creates the internal `text` trigger after successful recognition;
  clients cannot promote diagnostic/device uploads into commands. Existing
  `/bench`, touch, and remote Listen behavior is unchanged.
- At most two kiosk commands run globally, one per login, with 12 new commands
  per minute per login. The shared recognizer retains its existing bounded queue.
- Input audio stays in memory and never enters the clip or training archive.
  Request fingerprints, transcripts and text results persist in SQLite for
  replay protection. Up to 32 recent spoken replies are held in memory; new
  submissions evict completed entries older than 15 minutes.
- A dropped connection never causes automatic resubmission. A restart with an
  unfinished command returns an unknown result and does not repeat the action.
  A failed spoken reply preserves the text answer and does not repeat actions.
- After upload, a command may already be executing; closing the page does not
  undo it. Inspect the result/device state before issuing a replacement.

## Verification

```powershell
.\headend\.venv\Scripts\python.exe -m unittest headend.test_kiosk headend.test_text_commands headend.test_accounts -q
node tools/test_kiosk_capture.cjs
.\headend\.venv\Scripts\python.exe tools/check_kiosk_browser.py
```

The browser check uses a synthetic microphone, fake STT and fake Home Assistant.
It exercises real AudioWorklet capture, silence endpointing, cancellation,
permission denial, reply decoding, reload, session revocation, and tablet/mobile
layouts. It cannot establish real iPad microphone quality, Safari playback,
certificate trust, or long-running Guided Access behavior. Confirm those on the
iPad when using wake mode; desktop Chrome tests cannot establish iPad recognition
range, false-trigger frequency, battery use, or Safari's behavior over long sessions.

The wake worker check runs the actual shipped WASM and model, rejects silence and
a tone, checks reset isolation, and optionally checks private positive WAVs:

```powershell
.\headend\.venv\Scripts\python.exe tools/check_kiosk_wake.py --positive <private-16k-mono-wav>
.\headend\.venv\Scripts\python.exe tools/check_kiosk_browser.py --wake-audio <private-16k-mono-wav>
```

The second check uses the real model and microphone pipeline, but fake STT and HA:
it verifies one wake command, reply/rearm, explicit disable, and background teardown.
It also expires the actual 150-second idle callback, checks map activity resets
the timer, verifies a held wake tap cannot activate a light, runs wake detection
behind the black overlay, and checks sign-in appears after session expiry.
No private recordings belong in source control.

## Runtime build and attribution

`tools/wake-browser/worker.js` is the maintained source for the bundled
`headend/web/dist/wake/worker.js`. The kiosk's `hey-adam.tflite` and `model.json`
in that same output directory are inputs. Restore or change them as a pair,
then rebuild with:

```powershell
npm ci --ignore-scripts --prefix tools/wake-browser
npm run build --prefix tools/wake-browser
```

The lockfile pins `uww.js` 0.2.1 (MIT, MicroFrontend WASM built from
`pymicro-features` 2.0.2) and TensorFlow Lite JS/WASM (Apache-2.0). Only uww's
MicroFrontend is used; ADAM supplies capture, exact firmware integer quantization,
streaming inference, threshold averaging, lifecycle management, and command routing.
The build suppresses TensorFlow's eager empty-path probe and serves all assets
locally, with scalar and SIMD fallbacks and one inference thread. No CDN is needed.
The worker verifies the model SHA-256 before loading it. `SHA256.json` records
generated asset hashes; `LICENSES.txt` accompanies the runtime. The original wake
weights retain their noncommercial restrictions in `THIRD_PARTY_NOTICES.md`.
