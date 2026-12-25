# Touch interface

Operate the Waveshare **ESP32-S3-Touch-LCD-1.85C-BOX V2** with the **USB-C port
pointing down**. On the enclosure side in this orientation:

- **Upper physical button:** `BOOT` (`GPIO0`) — hold while resetting to force ROM download mode if needed.
- **Lower physical button:** hardware `RESET`.

Both current firmware targets use the same logical 360×360 UI; the 1.46 scales
it to 412×412 with inverse touch mapping. The physical button/orientation notes
above apply to the 1.85C BOX V2; see [BOARD_146.md](BOARD_146.md) for the new board.

Current firmware boots into the [illustrated sky home screen](SPACE_PANEL.md).
Controls start hidden so the clock, weather scene and any active countdown timer
bars remain unobstructed. Tap anywhere once to reveal the curved volume,
brightness and navigation controls; they hide automatically after eight seconds
of inactivity. That first tap never changes a level or opens a menu (except
tapping `[X]` → `[OK?]` on a countdown timer bar, tapping anywhere to silence a
ringing `00:00` timer, or tapping the center during active capture/playback to
stop it immediately).

## Screen map

| Control / page | Action |
| --- | --- |
| Left curved `+` / `−` | Adjust saved speaker volume by 10 (`0` to `100`; `0` mutes the amplifier) |
| Right curved `+` / `−` | Adjust saved backlight brightness by 10 (`10` to `100`) |
| Top / bottom arrow | Switch between Home and Settings (or step back from submenus) |
| Center tap | Hide visible controls when idle, silence a ringing timer, or cancel active listening/playback immediately |
| Home timer bar `[X]` → `[OK?]` | 1st tap arms gold `OK?` confirmation for 3 s; 2nd tap cancels the timer (tap bar body to cycle when 3+ active) |
| **Settings → Home** | Return to the live sky home screen |
| **Settings → Standby** | Set the inactivity timeout and choose a dim clock or a black screen |
| **Settings → Voice** | Toggle on-device **Hey Adam** wake detection (mute/enable), start a **Talk 8S** Wi-Fi capture, or view head-end pairing/poll status |
| **Settings → Voice → Pair / Server** | On v34+, enter a private LAN IPv4 address and an eight-digit dashboard code to pair over Wi-Fi |
| **Settings → Wi-Fi** | Scan 2.4 GHz networks, enter SSID/password, connect, or forget saved credentials |
| **Settings → Audio** | Play a test chime or 10-second tone, stop playback, or open **MIC TEST** |
| **Settings → Update** | Open a two-minute [signed firmware update](FIRMWARE_OTA.md) window on this speaker. **Cancel** closes the window before transfer. |

Touch brightness enforces a 10% minimum so the screen cannot be accidentally
blanked by touch (`brightness 0` remains available over USB for diagnostics).
Volume and brightness persist to NVS one second after the last adjustment. Each
tap steps once; holding or dragging does not auto-repeat. Volume uses a tapered
gain curve for finer control at low listening levels.

## Standby

Starting with v37, an idle speaker shows a dim clock on black after **5 minutes**.
To enter standby immediately, **tap the Home clock three times** with no more
than 400 ms between taps. The shortcut works with the controls hidden or visible.
Taps on the level controls, timer bars and menus never count toward it.

In **Settings → Standby**, use **−** and **+** to cycle through **Off**, **1**,
**2**, **5**, **10**, **15** and **30** minutes. Off disables the automatic
timeout. The triple tap still works. Choose **Clock** for the local time at 10%
backlight or **Black** for a blank screen with the backlight off. The underline
marks the current choice. The speaker saves both settings locally after a second.
The top arrow returns to Settings and the bottom arrow returns to Home.

**Tap anywhere once** to wake up at the usual brightness. That tap only wakes
the screen. An enabled **Hey Adam** detection, recording, spoken reply, page,
intercom call or ringing timer also wakes the display. Standby leaves Wi-Fi,
the microphone's existing wake setting, audio and timers running. A countdown
can continue in standby and wakes the display at zero, even if muted.
Ongoing sessions, firmware updates, Wi-Fi setup and pairing keep the display
awake. Routine server polls and weather changes do not reset the idle timer.

## Voice and head-end

Open **Settings → Voice** to manage network voice features on the unit:

- **Wake word toggle (mute / enable):** Enables or mutes local on-device
  **Hey Adam** (`hey_adam-20261030-c60f0456`) detection without clearing Wi-Fi
  or pairing. Muting pauses wake-triggered listening while leaving announcements
  and touch controls available; the setting persists across reboots.
- **Talk 8S:** Starts an immediate eight-second Wi-Fi microphone upload to the
  paired head-end (prepended with up to two seconds of rolling history) and
  returns to Home with green listening mist. Tap the center of the screen or
  **Stop** to cancel early.
- **Touchscreen pairing (v34+):** Join Wi-Fi, create a pairing code in the
  dashboard's **Pair a unit already running ADAM** section, then open
  **Pair / Server**. Enter the displayed Pi address and eight-digit code using
  the numeric keypad. `<` deletes a digit, **OK** accepts, and the top arrow
  cancels an edit. Tap **PAIR** and wait for **Paired - return Home**. If the
  speaker already has credentials, tap **REPLACE?** within three seconds to
  confirm replacement. Pairing creates a new speaker entry; an older entry is
  not automatically removed. See [Touchscreen pairing](TOUCHSCREEN_PAIRING.md).
- **Head-end endpoint rules:** Units pair from the touchscreen or over USB
  (including `headend config` over serial) using an explicit private LAN origin of
  the form **`http://<RFC1918-IPv4>:8765`** (for example
  `http://192.168.1.50:8765`). Use a static DHCP reservation or static LAN IPv4
  address for the Raspberry Pi head-end so paired speakers keep reaching it
  across router restarts. See [HEADEND_NETWORK.md](HEADEND_NETWORK.md).

## Audio and diagnostic microphone test

Open **Settings → Audio**:

- **CHIME** plays three ascending test notes; **TONE** plays a 440 Hz sine wave
  for ten seconds; **STOP** ends playback immediately.
- **MIC TEST** opens local hardware diagnostics showing live stereo ES7210 levels,
  **RECORD 8S**, **REPLAY** and **CLEAR**.
  - **RECORD 8S** captures clean 16 kHz stereo PCM into PSRAM while showing green
    mist on Home; tap the center to stop early.
  - **REPLAY** plays recorded channel 1 back through the speaker (scaled for
    audibility without modifying the raw buffer).
  - **CLEAR** frees the volatile diagnostic buffer (up to 15 seconds; replaced on
    the next diagnostic recording).

For browser-based waveform inspection, channel selection and USB clip download,
open `/bench` on a local head-end connected over USB (see
[HEADEND_TEST_UI.md](HEADEND_TEST_UI.md)). Normal wake questions, weather
answers, Home Assistant commands, conversation replies and multi-unit paging all
stream over Wi-Fi without a USB connection once paired.

## Wi-Fi rules and setup

Opening **Settings → Wi-Fi** automatically scans nearby **2.4 GHz** networks in
the background:

- **Supported networks:** **2.4 GHz (802.11b/g/n)** using **WPA2/WPA3 Personal**
  (or open networks with an empty password).
- **Character and length limits:** Network SSIDs support **1–32 printable ASCII
  bytes**. Passwords support **8–63 printable ASCII characters**.
- **Unsupported modes:** 5 GHz bands, WPA2/WPA3-Enterprise (802.1X), captive
  portals, hidden-SSID auto-discovery (use **TYPE** / **MANUAL** for hidden
  2.4 GHz SSIDs), and non-ASCII Unicode characters are not supported.

Tap the network-name field or **FOUND/SCAN** to browse discovered access points
sorted by RSSI, with `<` / `>` paging and **RESCAN**. Selecting a row populates
the SSID without connecting until you tap **CONNECT**. In the on-screen keyboard,
the lower-left mode key cycles lowercase, uppercase, digits/symbols and extended
ASCII punctuation; `SPC` inserts a space, `DEL` removes one character, `OK`
accepts the edit, and the top arrow cancels. Characters remain visible on-screen
to simplify entry on the 1.85-inch round LCD, while USB serial status output
redacts saved passwords.

**CONNECT** stores credentials in local NVS flash and joins asynchronously
(`CONNECTING` → `CONNECTED` with the assigned IPv4 address, or `JOIN FAILED`).
Saved Wi-Fi credentials reconnect automatically on boot; **FORGET NETWORK**
prompts for confirmation before erasing them.

## USB UI diagnostics

```powershell
python tools/control.py menu home
python tools/control.py menu settings
python tools/control.py ui status
python tools/control.py touch status
python tools/snapshot.py artifacts/screen.png
```

`ui tap X Y` injects logical coordinates into the UI handler for automated
regression checks (`tools/ui_check.py` and `tools/scan_check.py`). `touch target X Y`
displays a calibration crosshair and enables raw CST816 contact logging until
`menu home` or `touch off` is run.

Implementation modules: `firmware/main/ui.c` (screen layout and hit testing),
`touch.c` (CST816 polling and orientation unmapping), and `preferences.c` (NVS
persistence and asynchronous Wi-Fi management with a 6,144-byte system event task
stack). The factory application partition is 3 MiB, keeping NVS at `0x9000` (24 KiB).
