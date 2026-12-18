# Family accounts

Open **Menu > Users & access** (`/users`) while signed in as an administrator.
The existing account becomes an administrator automatically. Its password and
unexpired sessions survive the database migration.

## Provision a family member

1. Enter a unique username (3-40 letters, numbers, dots, underscores, or hyphens).
2. Choose a role. New accounts default to Viewer.
3. Set a temporary password of 12-128 characters.
4. Share the ADAM address, username, and temporary password privately.
5. The member signs in and chooses a different password before accessing devices.

Accounts are local to ADAM and separate from Home Assistant accounts. No email,
Discord, or cloud account is needed. This feature does not enable remote access.

| Role | Access |
| --- | --- |
| Administrator | All ADAM features, settings, map editing, and user management |
| Controller | Device dashboard, map status, and on/off commands for imported, enabled devices |
| Viewer | Device dashboard and map status; no device commands |

All members can change their own password and revoke their own sessions.
Family permissions cover the shared map and enabled inventory; there are no
per-room or per-device user grants. Additional device controls such as lock,
unlock, garage movement, dimming, and thermostat setpoints remain administrator
only. Cameras, speech recordings, model settings, and other administrative APIs
are not accessible to family roles.

## Devices and map

Family members land on `/devices` after sign-in. The device dashboard displays
imported, enabled inventory entries and offers only supported on/off actions to
controllers. Home Assistant inventory refreshes about once a minute; the page
shows when it was updated. Old or failed status reads appear as unavailable.
Commands use the existing device validation and readback behavior. A sent or
unconfirmed command is not represented as confirmed success.

The map is available at `/map`. Controllers can switch markers on or off;
viewers see status only. Only administrators can place, move, or remove markers.

## Managing access

Administrators can rename users, change roles, disable or delete accounts,
reset passwords, inspect sessions, or sign out one/all sessions for a member.
Username/role changes and disabling/deleting accounts revoke existing sessions.
Re-enabling an account does not restore revoked sessions. Password resets revoke
sessions and require a new password at the next sign-in.

Users change their own password at `/account` with their current password.
Changing a password signs out every session, including the current browser.
Regular sessions expire after 12 hours by default. Administrators can select
**Users & access → Manage → Stay signed in** to remove that limit for an account's
active and future regular sessions. Sessions using a temporary password still
expire after 12 hours. The kiosk's status checks renew the browser cookie for
one year. Clearing cookies requires signing in again. Turning this setting off
restores a 12-hour limit for active regular sessions. Expired and revoked
sessions stay signed out. Optional [wall-display sessions](WALL_DISPLAY.md)
are limited to the map and expire after 30 days without activity. Session lists identify browser/platform and last
activity without exposing session cookies or token hashes. The current
administrator cannot delete/disable/demote themselves, and at least one enabled
administrator must remain.

## Implementation and verification

`accounts.py` migrates the existing SQLite account/session tables transactionally.
The `State` class retains its login/authentication methods for existing callers.
Every authenticated request resolves the session's current user and role.
The HTTP middleware allows family routes explicitly; all other APIs default to
administrator access, including new routes added later. Device firmware and
camera-worker routes retain their independent credentials.

Account password payloads are bounded and validation failures omit submitted
values. Passwords use scrypt with individual random salts. Login sessions remain
random tokens, stored as SHA-256 digests. New family accounts require password
changes before any device or administrative access.

Run:

```powershell
.\headend\.venv\Scripts\python.exe -m unittest headend.test_accounts -q
.\headend\.venv\Scripts\python.exe tools/check_accounts_browser.py
```

The browser test uses temporary databases and synthetic Home Assistant devices.
It creates accounts, changes initial passwords, exercises controller/viewer
screens at mobile width, and revokes a session. It never opens real home devices.
