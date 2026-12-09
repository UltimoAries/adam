# Floor plan and light controls

Open **Menu → Map** on any ADAM page. The dedicated `/map` page replaces the
old Three.js sample on Home. Home retains resource readings, commands, speakers,
timers, intercom, and paging. All nine pages share the same navigation component,
with the current page identified and a keyboard-accessible Menu.

The Map supports a private PNG with configured room boundaries, persistent
indoor/outdoor light markers, and illumination based on live light status.
Custom room names and boundaries come from the private configuration, not
household-specific backend code. Administrators can upload a picture and draw
named zones directly in **Map maker**.

When no valid private layout is configured, the eight-space SVG fallback follows the
[map-tap-control reference](https://github.com/UltimoAries/map-tap-control): living
room, kitchen/dining, primary bedroom, hallway, bathroom, entry, guest room/office,
and patio. This is a fixed reference layout, not the user's actual floor plan.
The fallback room names/geometry are defined in code. Custom maps display only
their saved zones. Other device types and scenes are not supported on the map.
ADAM uses native HTML/CSS/JavaScript with locally served
assets; React, browser-only simulated state, and external CDNs are not required.

## Map maker

1. Sign in as an administrator, open **Map**, and select **Map maker**.
2. Choose a PNG, JPEG, or WebP layout picture and name the map. The picture is
   previewed locally; it is uploaded only when you save. Uploads are limited to
   20 MiB, 8192 pixels per side, and 16 million pixels total. The browser converts
   the picture to PNG, which must also fit the size limit.
3. Select **Draw zone**, then click or tap the corners around a room or area.
   Choose **Finish zone** and give it a name. Draw 1–40 zones with 3–40 corners
   each. Zones can share edges but cannot overlap or cross themselves. A zone
   can represent any part of an open-plan room, not just a physical room.
4. Select a zone to rename or delete it. Drag corners to reshape it, use the
   small **+** handles to add corners, or select a corner and choose **Delete
   corner**. Focused corners support arrow keys (Shift for fine movement).
   **Undo/Redo** covers zone edits; **Undo point** edits an unfinished drawing.
   Zoom helps with detail. On touchscreens, switch **Pan** on to scroll the
   picture, then off again to draw or move corners.
   Drag a zone's name to move its label inside the zone. Focus the label and
   use arrow keys (Shift for fine movement) for precise placement. Label moves
   support Undo/Redo; **Reset label position** restores automatic positioning.
   Saved label positions also appear on the normal map and wall display.
   If reshaping a zone leaves its label outside, the editor moves it back inside.
5. Select **Save map**. Saving validates the image and polygons and activates
   the map immediately, without restarting ADAM. **Cancel** discards the draft.
6. In **Edit mode**, choose an imported light, place it in a zone, and drag it
   to its position. Turn Edit mode off to operate lights. Ordinary lights
   illuminate their zone; lamps cast a smaller glow clipped to its boundary.

Existing custom maps open with their zones intact. Replacing the picture keeps
zones and normalized marker positions, so keep its framing aligned or redraw
the zones. **Clear zones** clears the draft and can be undone. On save, each
marker stays at its coordinates and is assigned to the containing zone. A
marker on a shared boundary keeps its previous zone if possible, otherwise the
first matching zone wins. Markers outside every zone become unplaced and can
be placed again. Draw outdoor areas in Map maker just like indoor zones.
Renaming a zone preserves marker placement. The save result reports how many
markers were kept, reassigned, or unplaced.

The editor never sends Home Assistant actions. Another tab changing the layout
or HA settings invalidates a stale draft save; cancel and reopen the editor to
load the latest map. Family accounts and wall-display sessions cannot edit maps.
The former automatic Front/Back bands are no longer added. Their old marker
records remain stored for recovery but appear unplaced when their zone is absent;
select those lights in Edit mode to assign them to your own zones.

## Private floor-plan artwork

The head-end optionally loads `headend/data/maps/layout.json` on startup. It
names a PNG in that same directory and defines room hit areas over the image.
White and near-white background connected to the picture's edges is made
transparent automatically in the map and editor. ADAM's current background then
shows through, including black on wall displays. Enclosed white details, colored
pixels, and existing transparency are preserved. This display treatment leaves
the saved original image and all zone coordinates unchanged. It applies to
existing maps and new uploads, up to 16 million pixels; larger legacy pictures
are displayed as originally uploaded. The
renderer preserves the image's aspect ratio while marker coordinates remain
normalized to 1000 × 700. On narrow screens the map scrolls within its panel.

The map viewport matches the picture exactly. Draw your own porch, yard, or
other outdoor zones anywhere within the picture, including its transparent
margin. No extra zones or borders are generated outside the picture.

The JSON contains `name`, `image` (a simple PNG filename), and `rooms`. Each room
has a stable `id`, a display `name`, a `points` polygon of `[x, y]` pairs, and an
`anchor` point inside that polygon for placement without dragging. Zone
labels can optionally store a separate `label_position: [x, y]` center
inside the polygon; omitting it uses the anchor. Moving a label does not move
lights or change zone boundaries. Rectangular
bounds are derived from the polygon; placement rejects points outside it,
including cutouts within an L-shaped room. Configuration is limited to 40 rooms,
40 points per room, and a 20 MiB PNG. Invalid configuration leaves the reference
map available with an error message, without stopping voice services.

### Prepare and install a custom image manually

1. Prepare a top-down **PNG** with final cropping and orientation. Convert other
   image formats to PNG first. Maximum size is 20 MiB, with each dimension from
   1 to 8192 pixels. Remove unwanted title boxes, scales, or area text in an image
   editor; ADAM does not remove them. Transparency outside the building is
   optional and allows the page background to show through.
2. Save it in `headend/data/maps/`, for example `floor.png`. Use a filename made
   from letters, digits, underscores, and hyphens with a lowercase `.png` extension.
3. Trace each room's interior boundary on the final image. Convert pixel
   positions to layout coordinates: `x = pixel_x / image_width * 1000` and
   `y = pixel_y / image_height * 700`, measured from the upper-left corner.
   List polygon vertices in perimeter order without crossing edges. Keep room
   polygons separate so illumination does not cover neighboring rooms.
4. Create `layout.json` in the same directory. Give each room a unique lowercase
   ID starting with a letter (up to 40 letters, digits, underscores, or hyphens),
   a display name, 3–40 polygon points, and an anchor inside it. Define 1–40
   rooms. Indoor and outdoor zones use the same format.
5. Copy both files to the running head-end's `headend/data/maps/` directory.
   On the Pi this is the host data directory mounted into the container, not
   the public web assets directory. Ensure the head-end user can read the files,
   then restart the head-end using the installation's existing Compose setup.
   The source packager does not include these private files.
6. Reload **Menu → Map**, check that boundaries align with the image, then use
   **Edit mode** to place imported lights. If configuration is invalid, the map
   shows an error and the fallback layout.

Minimal illustrative `layout.json` (replace the example polygon with your own):

```json
{
  "name": "Ground floor",
  "image": "floor.png",
  "rooms": [
    {
      "id": "room_a",
      "name": "Room A",
      "points": [[100, 100], [450, 100], [450, 400], [100, 400]],
      "anchor": [275, 250]
    }
  ]
}
```

Image labels are pixels: changing a room's JSON name does not change text printed
in the PNG. Room boundaries and names are not detected automatically.

Images are served through authenticated `GET /api/map/background` with no-store
caching, never through public `/assets`. The private image, room geometry, and
edit prompt stay in ignored `headend/data/maps/`. They are excluded from source
archives and public GitHub commits. Copy this private directory separately into
the Pi's data volume when deploying a custom map, then restart the head-end.

Each configuration has its own placement layout, keyed by the exact JSON file
bytes. **Map maker** creates a new revision and copies valid marker positions
to it before atomically publishing the configuration. The old marker set and
images remain stored. Direct manual JSON edits bypass this migration: even
formatting changes select a new placement set. Restoring the original JSON
bytes restores its markers. Back up the private map directory and database
before manual changes. Replacing PNG contents under the same filename without
editing JSON preserves positions, so keep the image framing aligned.

To preview private artwork with synthetic lights, set
`ADAM_MAP_PREVIEW_DIRECTORY` to the absolute path of the head-end data directory
before running the browser check below. It copies only the map configuration
and image into the temporary test directory; it never uses the real database
or HA connection. Screenshots remain in ignored `artifacts/map-lights/`.

## Place and move lights

1. Import and enable lights in **Menu → Device inventory**.
2. Open **Map**, turn **Edit mode** on, select a room, then choose a light in the inspector.
3. Select **Place in this room**. Adding lights uses free grid positions where
   possible. Multiple lights can share a room, with one marker per light.
4. With **Edit mode** on, drag a marker using mouse or touch. With a marker
   focused, arrow keys move it; Shift + arrow moves it in smaller steps. A
   selected light can also be placed by tapping a room in this mode.
5. The room selector and **Move to selected room** provide a non-drag alternative.
   **Remove marker** clears only its placement.

In Edit mode, selecting or moving a marker never operates the light, and the
inspector's device controls are disabled. Adding, moving, and removing markers
are available only in Edit mode. Turn Edit mode off when finished; clicking or
keyboard-activating a marker then switches that light on/off. The inspector is
hidden outside Edit mode and the map expands to fill the available width while
preserving the artwork's proportions. Room clicks do nothing in this view;
only markers operate lights. Command feedback appears above the map.
Positions are stored in
SQLite on the head-end, not browser storage, and survive reloads and restarts.
All zones use the reference's 1000 × 700 plane. Placements must remain within
their selected zone. Existing four-room assignments migrate once: Living room
and Kitchen retain their rooms; Bedroom becomes Primary bedroom and Study
becomes Guest room / office. Their light identities are preserved. Removing a
migrated marker does not recreate it on restart.

## Lamps

Imported, enabled `light.*` devices whose displayed ADAM name contains the whole
word **lamp** or **lamps** (case-insensitive) use individual pools of light.
For example, **Bedside Lamp 1** qualifies; **Bedroom Light** does not. This uses
the name shown in Device inventory, not Home Assistant labels or hidden aliases.

Place a lamp through **Edit mode**, the room selector, and **Place in this room**,
then drag it to its actual position. Each confirmed-on lamp illuminates outward
from its own marker, fading with distance and following its reported brightness.
The circular glow follows the marker during editing and is clipped to the room's
boundary. Multiple lamps have separate glows. An off, unavailable, disabled, or
removed lamp contributes no glow; an unplaced lamp does not illuminate the map.

Lamps do not turn on the room-wide illumination or shift its center. Other lights
retain the existing room illumination. All devices still count toward the room's
on/off summary. Renaming a device updates this behavior without moving its marker.
Placement never sends a light command; normal marker controls remain unchanged.

## Status and control

- Gold markers indicate on; gray markers indicate off; dashed amber markers
  indicate unavailable. Labels and accessible names also expose these states.
- With Edit mode off, clicking a marker sends an explicit on/off command and
  updates its reported state. While the request and status refresh are pending, further
  commands are disabled. The map never assumes success before reading status.
  The notice above the map shows the server's confirmed, sent, or unconfirmed
  result. Detailed device controls remain available from Device inventory.
- Unknown, missing, disabled, or disconnected lights are never presented as off.
  Their controls are unavailable. Retained placements remain removable.
- Rooms with assigned lights darken when all are confirmed off. At least one
  confirmed-on non-lamp light adds a warm radial glow centered on those markers;
  reported brightness changes its intensity. The overlay follows each room's
  polygon, preserving walls and neighboring rooms. Unassigned rooms receive
  lighter shading; unavailable readings clear stale illumination and use a dashed border.
- Status refreshes every five seconds while visible. Tabs share the server's
  five-second HA state cache. The checked time describes the HA fetch, not the
  time the physical light last reported. Failed reads discard stale on/off
  status. Hidden tabs stop polling; session expiry clears the map and inspector.
- Placement and action requests include an opaque settings version. A changed
  HA connection or inventory invalidates stale requests; marker data is scoped
  to the HA origin. Actions cannot silently target the same entity ID on a new
  HA server.

## Implementation

`headend/map_layout.py` loads private files and validates uploaded PNG pixel
streams and simple, non-overlapping zone polygons. Upload validation strips
ancillary image data and bounds decompression without adding a Pi dependency.
`headend/map_lights.py` supplies fallback geometry, validates
placements, stores markers, and caches live status. `floor-plan.js` renders SVG
rooms and HTML markers, handles touch/keyboard placement, and sends marker toggles.
`map-maker.js` manages picture previews, draft zone editing, and explicit saves.
`map-artwork.js` removes edge-connected white background for display, keeps the
original upload intact, and releases processed image URLs on replacement/logout.
`navigation.js` and `navigation.css` define the shared navigation.

| Route | Purpose |
| --- | --- |
| `GET /api/map/lights` | Layout geometry, light capabilities, placements, live status, and settings version |
| `GET /api/map/background` | Optional private PNG; requires sign-in and is not browser-cached |
| `PUT /api/map/layout` | Administrator-only save of `{version, name, rooms, image_base64}`; omit or use null image to keep artwork |
| `PUT /api/map/lights/{entity_id}` | Save `{room_id, x, y, version}`; `room_id: null` removes the marker |
| `POST /api/map/lights/{entity_id}/actions` | Send `{action, value, version}` through existing validated light controls |

All API routes require sign-in and the existing origin checks. Layout and marker
placement writes require an administrator; family accounts retain their existing
read and bounded on/off permissions.
The action route permits only lights and bounded on/off, brightness, color
temperature, and color actions. It delegates to `HomeAssistantService`, which
validates the enabled inventory, rebuilds the service call from live
capabilities, and checks the settings revision before sending. It never retries
a service POST. Tokens and HA origin URLs are not returned by the map API.

Run from the repository root:

```powershell
.\headend\.venv\Scripts\python.exe -m unittest headend.test_map_lights -q
.\headend\.venv\Scripts\python.exe -m unittest headend.test_map_maker -q
node tools/test_map_artwork.cjs
.\headend\.venv\Scripts\python.exe tools/check_map_lights_browser.py
$env:ADAM_MAP_MAKER_CHECK='1'
.\headend\.venv\Scripts\python.exe tools/check_map_lights_browser.py
Remove-Item Env:ADAM_MAP_MAKER_CHECK
```

The browser check uses a temporary server/database and synthetic HA lights.
It exercises marker toggles, edit/view separation, mouse/touch/keyboard movement,
persistence, unavailable-state recovery, mobile layout, removal, session expiry,
and shared navigation across nine pages. It sends commands only to the mocked
HA transport. Screenshots and logs stay in ignored `artifacts/map-lights/`.
Set `CHROME_BIN` if needed; the check requires Chrome/Chromium and `websockets`.
The private-artwork mode checks white-background transparency, unchanged colored
pixels, preserved interior whites, saved-zone-only geometry, and logout cleanup.
The map-maker mode uses a generated JPEG and tests upload, polygon drawing,
renaming, mouse/touch/keyboard corner edits, undo/redo, corner insertion/removal,
marker migration, save/reload, zone illumination, and logout clearing the draft.
Its screenshots and logs stay in ignored `artifacts/map-maker/`.
