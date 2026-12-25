# Updating a speaker over Wi-Fi

Starting with v36, a speaker can accept a signed application directly from the
build computer. The paired head-end can keep its existing software. An update
requires a tap on that speaker, a working Wi-Fi connection, a recent head-end
poll and the installation's private signing key. Update one idle speaker at
a time. Keep it connected to power.

## One-time USB setup

1. Check the board with **status** over USB. Use **185** for the 1.85C BOX V2
   and **146** for the non-suffixed 1.46. Both identify as ESP32-S3 to esptool.
   Their audio wiring differs. Never choose a target from the chip type alone.
2. Use Python with the **cryptography** package (included in the ESP-IDF Python
   environment). Run the following once per installation from the project root.

    ~~~powershell
    python tools/ota.py init-key
    ~~~

   Protect and back up **backups/ota-signing/adam-ota.pem** privately. The key
   is unencrypted. Keep it off the Pi, devices and public repositories.
   The command reuses an existing key, exports **firmware/ota-public.der**
   and refuses mismatches. Only the public key goes into builds. A build
   without it cannot open an OTA window. Losing the private key requires
   another USB installation to establish a new key.
3. Use ESP-IDF 5.5.1, the matching wrapper and its board-specific configuration.
   On an existing checkout, enable **CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y**
   in the relevant local sdkconfig if it predates this default. Reconfigure
   after exporting a key. Check the application before flashing.

    ~~~powershell
    # 1.85C BOX V2 only
    .\tools\idf.ps1 reconfigure
    .\tools\idf.ps1 build
    python tools/ota.py check --board 185

    # 1.46 only
    .\tools\idf146.ps1 reconfigure
    .\tools\idf146.ps1 build
    python tools/ota.py check --board 146
    ~~~

4. Save the entire 16 MiB flash to a new private file before changing the
   partition table. Verify the length and record its SHA-256. The backup
   contains Wi-Fi credentials and the speaker token. The example below uses
   ESP-IDF's esptool 4 and the 1.85C wrapper. Substitute the actual port and
   a unique, ignored backup pathname. For a 1.46 use **idf146.ps1** instead.

    ~~~powershell
    python -m esptool --chip esp32s3 -p COM6 read_flash 0 0x1000000 backups/unit-before-ota.bin
    Get-FileHash backups/unit-before-ota.bin -Algorithm SHA256
    .\tools\idf.ps1 -p COM6 flash
    python tools/control.py --port COM6 ota status
    ~~~

   Use the full USB flash operation for migration. It installs the bootloader,
   partition table, factory app and blank OTA selection data. It preserves NVS.
   An app-only flash on a v35 layout cannot enable OTA. Verify **enabled=1**,
   **slot=factory**, normal touch, wake, and paired operation before proceeding.

## Subsequent updates

Build and check the matching target as above. On the speaker, reveal the
controls, open Settings and tap **Update**. Enter its displayed address and
12-digit ID in the command. This example uses placeholders.

~~~powershell
python tools/ota.py upload --board 185 --host 192.168.1.50 --device 012345abcdef
~~~

The window lasts two minutes. Cancel closes it before an upload starts.
Wake capture, Listen, paging and intercom are held off while reserved. End
existing calls and timers before opening the window. USB diagnostics also
support **ota open**, **ota cancel** and **ota status**.

The speaker accepts one signed attempt and displays progress. After transfer,
wait for **Update verified** and the normal home screen. The upload response
only confirms selection of the new image. Check the version in the dashboard
or open Settings → Update again to inspect the running version, then cancel.
An unchanged version is permitted for signed development builds. USB status
also shows the running slot and whether the trial is still pending.

## Recovery and trust

The USB recovery app stays at 0x10000. Updates alternate between two 3 MiB
slots at 0x310000 and 0x610000. The 8 KiB OTA selection region is at 0x910000.
The original NVS and PHY locations are unchanged. The first boot must render
frames, start touch, audio, microphone and wake detection, and get a fresh
paired panel response. The new image can be accepted after ten seconds.
An unconfirmed boot restarts after 90 seconds. A reset before confirmation
lets the rollback-enabled bootloader return to a previous image or factory.
If a unit cannot boot, use its matching known-good full USB build or its own
verified pre-migration backup. Never restore a backup to another speaker.

TCP 8766 is open only during an update. LAN HTTP is unencrypted. The speaker
checks a P-256 ECDSA signature over the board, hardware ID, fresh random
challenge, image length and SHA-256. It buffers the application in PSRAM,
checks the digest, board, release and embedded key, then uses the ESP-IDF
inactive-slot APIs. Only application images travel over this interface.
This protects update authorization on a trusted LAN. It does not enable
hardware Secure Boot, burn eFuses, encrypt flash or protect against physical
USB reflashing. Do not forward this port or expose it to the internet.

Run **python -m unittest tools.test_ota -v** for offline checks. See the
[ESP-IDF partition guide](https://docs.espressif.com/projects/esp-idf/en/v5.5.1/esp32s3/api-guides/partition-tables.html)
and [rollback behavior](https://docs.espressif.com/projects/esp-idf/en/release-v5.5/esp32s3/api-reference/system/ota.html).
