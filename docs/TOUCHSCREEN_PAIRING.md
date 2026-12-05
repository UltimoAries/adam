# Touchscreen pairing

Firmware **v34-185** and **v34-146** can pair with the head-end over Wi-Fi.
Initial firmware installation still requires USB. Earlier firmware can still
use the dashboard's **Pair through head-end USB** workflow.

1. On the speaker, open **Settings → Wi-Fi**, choose a 2.4 GHz network, and connect.
2. In a signed-in ADAM dashboard on any computer or phone, expand
   **Pair a unit already running ADAM** under **Rooms & units**.
3. Under **Pair from the touchscreen**, enter a speaker name, confirm the
   head-end LAN URL, and select **Create pairing code**.
4. On the speaker, open **Settings → Voice → Pair / Server**. Enter the displayed
   Pi IPv4 address (only the address, such as `192.168.1.50`) and eight-digit code.
   The keypad's `<` deletes, **OK** accepts, and the top arrow cancels an edit.
5. Tap **PAIR**. Wait for **Paired - return Home**, then use the top arrow to
   return through Voice to Home. The dashboard will show the speaker online
   when it starts polling.

The speaker automatically uses `http://<address>:8765`. Only RFC1918 IPv4
addresses are accepted. Reserve the Pi's address in DHCP. Credentials persist
across power cycles; no USB connection is needed after setup.

The code expires after five minutes and enrolls one speaker. Generating another
code invalidates the previous unused code. **Cancel code** invalidates an unused
code without changing any registered speaker. Code creation, status, and
cancellation require administrator sign-in; the device claim endpoint accepts
the code without a browser session. Claims are limited to six attempts per
source address per minute and thirty globally per minute, including malformed
requests. Error responses do not echo the submitted code or device nonce.

Enrollment and device creation share one SQLite transaction. Only hashes of the
code, request nonce, and device token are stored. The device generates a random
128-bit request nonce and saves the pending request in NVS before contacting the
head-end. During the code's lifetime, retrying the same address/code on that
speaker recovers the same identity after a dropped reply or either side
restarting. A different speaker cannot reuse the consumed code. Expired rows
are pruned during code creation/claims, and enrollment storage is bounded.

If the speaker reports a network or save failure, retry the **same code** before
it expires. If it expires after the dashboard reports credentials issued but
the speaker never confirms saving them, a new enrollment may leave the earlier
entry offline. Do not repeatedly generate new codes to troubleshoot a network
problem. Check Wi-Fi and the Pi address first. Older head-ends without this
feature report a failed pairing attempt; update the head-end before pairing.

On an already paired speaker, **PAIR** changes to **REPLACE?** for a three-second
confirmation. Successful pairing replaces that speaker's saved credentials and
creates a new fleet entry; the previous fleet entry is not automatically deleted.
Failed requests leave the current in-memory credentials in use. USB pairing
remains available.

The flow uses ADAM's existing trusted private-LAN HTTP transport. Pairing codes
are not a substitute for an encrypted network.

Validation:

```powershell
.\headend\.venv\Scripts\python.exe -m unittest headend.test_pairing -q
.\headend\.venv\Scripts\python.exe tools/check_pairing_browser.py
.\tools\idf.ps1 build
.\tools\idf146.ps1 build
```

The browser check uses a temporary fake head-end and a separate headless Chrome
profile; it never pairs a real speaker.
