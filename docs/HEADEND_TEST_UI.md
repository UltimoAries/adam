# Local Voice Bench (`/bench`)

Sign in to the head-end at **http://127.0.0.1:8765** (or `http://<headend-ip>:8765`),
then open **Audio bench** (`/bench`).

`/bench` is the USB and WAV diagnostic workbench inside the unified head-end web
application, alongside the main `/` fleet and paging dashboard,
`/home-assistant` device inventory, `/queries` weather settings, `/voices` TTS
library, `/training` interaction archive, and `/models` speech/LLM routing
controls. See [HEADEND_NETWORK.md](HEADEND_NETWORK.md) for normal Wi-Fi
operation.

```powershell
./tools/start_headend.ps1 -Lan -OpenBrowser
./tools/stop_headend.ps1
```

While paired speakers stream over Wi-Fi on `/`, the **Record / Fetch / Replay**
device controls on `/bench` operate over a local USB Serial/JTAG connection
(default `COM6`; override with `VOICE_USB_PORT`).

## Compare installed speakers

Open **Audio bench → Compare two Wi-Fi speakers** (`/acoustics`) as an administrator.
Choose the speakers in V4 and V5. For site-specific defaults, an optional private
`headend/data/acoustic-mounts.json` maps paired unit IDs to `"V4"` and `"V5"`.
The dropdowns only change the current comparison. No flashing or USB cable is needed.

### Automatic phone test

1. Place the mounted speakers next to each other, facing the same way with both
   mic openings clear. Keep the units at equal height and distance from the
   phone. Turn off Bluetooth audio and use a fixed media volume.
2. Open **Phone test** on the phone. Verify the speaker assignments, select
   the left mount and enter the distance. Tap **Start phone test** once.
   The phone plays “Hey Adam, what time is it?” from a built-in recording.
   **My recording** lets you use a local 0.5–4 second file of that phrase.
   The browser does not send the file to the server. The speaker microphones
   still capture the sound and the usual archive and clip settings apply.
3. Keep the screen awake and this tab visible. The page requests a screen
   wake lock where available. Changing tabs, locking the phone or tapping
   **Stop test** stops further trials. A recording already started may finish.
4. Run again with the mounts swapped left to right, keeping the phone fixed.
   If you can, also exchange the speaker units between the two mounts and
   reselect their V4/V5 assignments. A result that follows the unit can be due
   to that microphone rather than its mount. Try a second distance and a real
   voice sample before making a final choice.

Each run starts with three full-level pickup trials after the chimes settle.
Wake trials repeat at 0, −6 and −12 dB relative to the recording's playback
level. Quick, Standard and Extended run one, three or five cycles, respectively.
These are digital gain settings. Actual acoustic output depends on the phone.
The phone waits for each result and allows 2.2 seconds for the speakers to
reset. During wake trials one unit's chime might affect its neighbor.

Compare full requests first, then wakes at each level. An invalid result on
either side removes the pair from scoring. Transcription failures exclude the
pair from the request comparison. A verified missing upload still counts as a
miss. Pickup medians use paired, unclipped measurements with a usable noise
estimate. The margin comparison is the median of the paired differences.
If both units score perfectly, lower the phone volume for a new run.

After playback and scoring finish for each step, the phone saves the paired
results on the head end. Administrators can reopen and export the last 20
runs, including partial ones. The comparison log stores measurements, outcomes,
the time, source type, position, left mount and device details in
`acoustic_results`. It stores no audio, filenames or transcript text. The
built-in voice (`headend/web/dist/comparison-voice.pcm`, 16 kHz mono signed
16-bit little-endian) is a fixed synthetic sample generated with OpenAI Sound.

### Single trial

1. Choose **Both together** for a common listening position. To compare across
   different rooms, use **V4 only** and **V5 only** at the same measured distance,
   height and angle. Enter the same position label for both. Keep the same
   microphone gain and playback volume. The device does not report gain over Wi-Fi.
2. Start a trial, stay quiet, then say **“Hey Adam, what time is it?”** once
   on the signal. Optionally choose the same short local audio file on each run.
   The browser plays the file through its current output. The selected speakers
   record what they hear. Other speakers can still respond normally.
3. Run at least ten attempts per position. Use **Undo last** if you missed the
   signal. Single trials are page-local. Export the CSV before leaving the page.
   Undo only changes this log.
   Normal Wi-Fi recording, STT and archive settings still apply. No extra audio
   store is created.

**Wake & request** leaves on-device detection running. The server watches for
the first real wake upload per selected speaker. The window lasts at most
eight seconds including a 2.5-second quiet countdown. Test uploads are tagged
at arrival and never dispatch commands or speak replies, even if recognition
finishes later. A miss requires a subsequent idle poll within three seconds.
No upload can mean a missed wake or a failed upload. Busy, interrupted or
unconfirmed attempts are excluded. Only successful uploads have level data.
The request score checks for the words “what time is it” in the transcript.
Misses count against that score. STT errors do not.

**Microphone pickup** issues a single eight-second Listen per selected speaker.
Wake inference pauses during Listen. The prompt waits for all uploads to start
and allows 1.6 seconds for the last chime to settle. A start difference over
two seconds invalidates the pair. The devices poll independently, so this
comparison is not sample-synchronized. Cancel stops scoring and pending offers.
An already-started recording finishes on the speaker.

Levels are the strongest 200 ms RMS in the original 16 kHz mono PCM, measured
in dBFS before STT gain. Wake uses up to 1.5 seconds immediately before the
trigger. Pickup covers the prompted phrase from 0.1 seconds before the signal
through four seconds after it. Room level uses the median 20 ms frame power
from the earlier pre-roll or the quiet interval after the Listen cue. Margin
is the difference in dB. Insufficient history and digital silence can leave
fields blank. Use wake and request rates as the primary measures and pickup
levels to investigate differences. Room acoustics remain a factor unless you
compare both mounts in the same location with the same speaker.

## Using the diagnostic bench

1. **Record 8 sec** starts a local stereo diagnostic capture on a USB-connected
   box while its screen shows green listening mist, then fetches the completed
   clip automatically. **Stop** ends capture or box playback early. **Fetch
   latest clip** imports a diagnostic clip already recorded from **Settings →
   Audio → MIC TEST**.
2. Choose a clip and use the browser player to inspect it. Select original
   stereo, Microphone 1 or Microphone 2, with optional `0 / +12 / +24 / +30 dB`
   review gain for quiet recordings without altering the stored WAV.
3. **Replay latest on box** plays the device's current PSRAM diagnostic buffer
   using the selected channel. Uploaded library WAVs stay in the browser/server
   library rather than overwriting the device's diagnostic RAM buffer.
4. **Transcribe clip** runs English speech-to-text (`faster-whisper` `base.en`
   CPU INT8 locally, or the configured recognition route) after capture or
   upload completes. Optional input boost runs before VAD/recognition, and
   **Cancel** suppresses pending output.
5. **Upload a WAV** (or drag and drop): accepts 16-bit PCM mono/stereo WAVs at
   `8..48` kHz, up to 15 seconds and 4 MiB, preserving the uploaded bytes intact
   while converting the chosen channel to 16 kHz for STT.

Diagnostic clips are stored under `headend/data/clips/` with a **48-clip /
64 MiB** cap until explicitly deleted. Bench transcription jobs live in memory
and intentionally **never** trigger Home Assistant actions, weather pages, or
spoken LLM replies, keeping `/bench` safe for acoustic and recognition testing.

## ES7210 capture verification notes

Firmware v8 resolved an early bring-up bug where ES7210 register `0x08` was
written as `0x00`, zeroing 87.5% of frames in a repeating 16-frame pattern.
Preserving the two-channel rate field (`0x10`) eliminated all periodic sample
gaps across both digital loopback and acoustic 700 Hz tests, yielding clean
stereo playback and sub-second warm transcription (~485 ms on CPU `base.en`).

## Setup on a fresh checkout

```powershell
py -3.12 -m venv headend/.venv
headend/.venv/Scripts/python.exe -m pip install -r headend/requirements-lock.txt
headend/.venv/Scripts/python.exe tools/fetch_stt_model.py
./tools/start_headend.ps1 -OpenBrowser
```

`headend/stt-models.json` pins the local Whisper model revision. Normal head-end
startup runs in offline model mode and expects local model/tokenizer files to be
present. Set `VOICE_USB_PORT` if the speaker unit enumerates on a serial port
other than `COM6`.

## Bench API endpoints

All bench endpoints require an authenticated administrator session (interactive
OpenAPI `/docs` and `/redoc` routes are disabled in `headend/server.py`):

| Endpoint | Purpose |
| --- | --- |
| `GET /api/health` | Server/model readiness and active transcription job state |
| `GET /api/clips` | List stored diagnostic clips and raw channel metrics |
| `POST /api/clips` | Upload raw WAV bytes (optional URL-encoded `X-Filename` header) |
| `GET /api/clips/{id}/audio` | Fetch original WAV (`channel=1\|2` and `gain_db=12\|24\|30` build a review copy) |
| `DELETE /api/clips/{id}` | Delete a stored diagnostic clip |
| `POST /api/clips/{id}/transcriptions` | Start `{ "channel": 1, "boost": true }` recognition job |
| `GET /api/jobs/{id}` | Poll job status, transcript, latency and source clip/channel |
| `POST /api/jobs/{id}/cancel` | Cancel/suppress a pending transcription job |
| `GET /api/device` | Read USB-connected microphone, playback and UI state |
| `POST /api/device/record` | Start `{ "seconds": 8 }` USB diagnostic capture |
| `POST /api/device/fetch` | Download the unit's completed RAM clip into `headend/data/clips/` |
| `POST /api/device/replay` | Replay `{ "channel": 1 }` from the unit's diagnostic RAM buffer |
| `POST /api/device/stop` | Stop active USB capture or playback |

## Verification

```powershell
headend/.venv/Scripts/python.exe -m unittest headend.test_server headend.test_session -v
```

Automated tests cover WAV validation, byte-exact storage, sample-rate conversion,
channel isolation, concurrency, job cancellation, upload bounds and USB device
route handling.
