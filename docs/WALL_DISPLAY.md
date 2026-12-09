# iPad wall map

The ADAM wall map is available at `/map?wall=1`. It supports light on/off control,
fits landscape or portrait tablet screens, and fades to black after **150 seconds
(2 1/2 minutes)** without interaction. The first tap wakes the display only; tap
again to control a light after its state refreshes. **Darken screen** starts the
screensaver immediately.

## Set up an iPad (9th generation)

1. Connect the iPad to the same network as ADAM.
2. In Safari, open `http://<headend-lan-ip>:8765/map?wall=1`.
3. Use **Share > Add to Home Screen** and name it ADAM. Enable **Open as Web App**
   if your iPadOS version offers that option. Open the new Home Screen icon before
   signing in so the dedicated web app receives its own session.
4. Sign in with an Administrator or Controller account and tap **Enable wall
   display**. A Viewer account produces a read-only wall display instead.
   Complete any required first-login password change before enabling the display.
5. In **Settings > Accessibility > Guided Access**, enable Guided Access, set its
   passcode, and set **Display Auto-Lock > Never**.
6. Return to ADAM, triple-click the iPad's **Home button**, and start Guided
   Access. Leave **Touch enabled** and do not set a Guided Access time limit.
7. Set a comfortable display brightness and keep the mounted iPad powered.

Apple's setup references:
- [Guided Access](https://support.apple.com/en-us/111795)
- [Add a web app to the iPad Home Screen](https://support.apple.com/en-gb/guide/ipad/ipad8f1f7a29/ipados)

The webpage renders black; it does **not** switch off the LCD backlight or change
system brightness. Guided Access keeps iPadOS from locking the app. The web
feature cannot configure Guided Access, bypass the iPad passcode, or unlock the
iPad after a restart. Those device settings must be applied on the iPad.

## Session and data behavior

Enabling wall display rotates only the current browser's session. It limits that
session to reading the map and (for Controller or Administrator accounts)
sending light on/off commands. It cannot edit markers, read recordings/cameras,
change settings, or manage accounts, even if an administrator enabled it.
Other browsers remain signed in with their existing permissions.

Wall sessions renew while used and expire after 30 days without server activity.
Regular browser sessions still expire after 12 hours. Password changes, account
disabling/deletion, role changes, and session revocation invalidate wall sessions
as well. Use **Users & access > Manage > Signed-in sessions** on another device
to revoke the session labeled **Wall display (map only)**. To leave wall mode on
the iPad, tap **Sign out**, then sign in normally again.

While black, the page stops polling map/device status and sends a small session
check once per minute while visible. Wake marks cached device states unavailable
until fresh status arrives. An offline display cannot issue controls from stale
state; it retries when connectivity returns. No home-device commands are sent by
the screensaver or by its wake gesture.

## Verification

```powershell
.\headend\.venv\Scripts\python.exe -m unittest headend.test_accounts -q
.\headend\.venv\Scripts\python.exe tools/check_wall_display_browser.py
```

The browser check uses synthetic lights and iPad-sized touch viewports. It waits
for the real 150-second timer, checks that the wake tap sends no command, then
checks light control, offline recovery, reload, and session revocation. It does
not configure or emulate iPadOS Guided Access; verify that setting on the actual
iPad before mounting it.
