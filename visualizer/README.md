# Orbital Field: walkable satellite-pointer array

This local browser viewer can run independently or mirror the desktop app.
Virtual pointers reuse the desktop tracker and simulated controller. The viewer
never opens a hardware port or sends commands to a physical device.

From the project folder, run:

```powershell
.\.venv\Scripts\python.exe orbit_visualizer.py
```

On Windows you can also double-click `run_visualizer_windows.bat`. The launcher
opens **http://127.0.0.1:8765**. Keep Python running while using the page; Ctrl+C
in its terminal stops the server. If that port is already in use, stop the old
visualizer or choose `--port 8766`. After Python code changes, restart the server
and reload the browser. There is no Node/npm build or CDN dependency.

## GitHub Pages demo

The browser demo uses recorded CelesTrak orbital elements, the bright-star
catalog, and direct pointing for Single and Array scenes. Choose a full recorded
set under **Settings → Satellite catalog**. Bright satellites loads first.
All Active, Space Stations, Weather, and Navigation load on demand. **Snapshot
time** returns to the selected catalog's capture time. The **Info** tab shows
the capture time and latest element epoch in UTC.

The five full datasets were exported from the Pi's CelesTrak cache on
2026-12-17. Playback calculates positions from those saved elements in the
browser. For live aircraft, servo-motion
simulation, and desktop sync, launch the local viewer above.

From the project root, build and preview the same files that Pages publishes.

```sh
python tools/build_pages.py
python -m http.server 8766 --bind 127.0.0.1 --directory .review/pages
```

Open `http://127.0.0.1:8766/` to launch the visualizer.

On GitHub, choose **Settings → Pages → Source → GitHub Actions**. Then run
**Publish visualizer demo** from the **Actions** tab on the default branch.
The workflow publishes the visualizer and its demo assets. The Pi
controller and its settings stay on the Pi.

## Viewer and controls

The viewer fills the browser window. **Settings / Info** opens an overlay panel
without resizing the scene; it starts collapsed. Use **Settings** for the camera,
layers, array, targets and playback, and **Info** for controls, data and satellite
details. Close it with **×**, the same toggle, or Escape. Closing returns keyboard
focus to the scene. On touch screens the walking arrows remain available.

**Playback** has a UTC date/time picker: choose a date and time and press
**Set time** (or Enter). The slider seeks within the next hour; **Now** resumes
the current time at 1×. Playback controls remain available during servo sync;
editing them switches this viewer to independent playback. It leaves the
desktop app running as before. Dates outside the loaded orbit data can still
show the star sky; satellites need matching orbit data.

**Stars** and **Constellations** start on. The random decorative background has
been replaced with the desktop app's **919 cataloged bright stars** and **12
constellation guides**. Star directions follow the same observing time and
location as the satellites, including servo sync, historical times and playback.
**Star / constellation labels** starts off and labels the brightest stars and
the guide names when enabled. The guides are schematic recognition aids from
`astronomy.py`, rather than official constellation boundaries.

The sky uses a camera-centered sphere to preserve directions as you walk or zoom;
its drawing radius is not a stellar distance. Earth occludes the sky at every scale.
Star size/brightness follows magnitude in three visual bands. Positions include
the desktop model's proper motion and precession. Date corrections refresh every
six simulated hours, with continuous mean sidereal rotation between snapshots.
The sky loads independently of satellite catalogs and works offline.

**Live aircraft** starts on and uses ADSB.lol reports within **100 km** of the
field. Aircraft are **cyan diamonds**, shown only above the location's horizon.
Use **Now**, normal **1×** playback and a current observing time (or a live servo
sync session). Paused, accelerated and historical playback hide aircraft and
stop new feed requests. Aircraft do not need a working satellite catalog.

Under **Aircraft options**, labels include straight-line range and paths show
the last **five minutes of observed positions**, without joining report gaps
over 30 seconds. Click an aircraft for range, altitude, callsign and report age.
This is a display-only layer: aircraft are excluded from laser assignments and
cannot be aimed at or followed. Reports refresh every **10 seconds**; positions
older than **30 seconds** disappear. Positions are last observations, without
extrapolation. GNSS altitude is preferred; barometric fallback is marked approximate.

Aircraft requests share the field coordinates with ADSB.lol. Data availability
depends on receiver coverage and the provider's quotas. HTTP backoff is respected;
feed errors and Retry appear in Aircraft options. Turning the layer off stops
new requests. No live aircraft data is downloaded by the automated fixtures.

**Satellite labels** and **Pointer labels** have independent toggles
under **Show** and start **off**. Satellite labels annotate tracked objects in
the sky; pointer labels annotate their ground emitters. Clicking a satellite
opens its details in the Info panel.

By default the map shows **every satellite above the horizon at the ground location**
from the selected catalog with usable orbit data, at the displayed observing time.
There is no nearest-object cap or orbit sampling option. The default horizon filter
applies in ground and Earth views, to map dots, satellite labels and tracked paths.
It updates as objects rise and set. “Above horizon” means geometric elevation
of at least 0°, without considering sunlight, weather or naked-eye brightness.
Try **All active satellites** or **Navigation satellites** and refresh their data
to include more distant objects. **Info → Data** shows above-horizon and loaded
catalog counts. Scroll out beyond the Earth shortcut to see distant orbits.
Click a satellite for both altitude and straight-line range from the pointer;
these are different distances. Satellite positions are never scaled inward.

Turn on **Show → All satellites** to include every usable orbit in the selected
catalog, including those below the ground location's horizon. **Blue** dots are
above that horizon; **amber** dots are below it. The legend appears beside the
toggle. Colors update as objects rise and set, independent of where the camera
is looking. Tracked below-horizon labels and paths use amber too. Zoom out and
orbit the Earth to see them; Earth still hides objects behind it from the camera.
This choice changes the display, leaving automatic target selection, playback
and the camera alone. Turning it off immediately restores the horizon filter.

## Sync with the servo app

1. Restart the desktop app and visualizer after updating the code. Demo mode
   (`python app.py --demo`) works too.
2. Open **Settings / Info** and turn on **Sync with servo app**. This switches
   to **Single**. **Array** remains available; switching back keeps sync connected.
3. Start or stop following in the desktop app as usual.

The **Servo pointer** mirrors the mount's reported pan/tilt, including
slewing, stopping, centering and pre-positioning across a gap. Its beam follows
the commanded direction when the laser is on; it need not touch the target yet.
This stand sits at the exact desktop observer coordinates in the field.

Sync inherits location, observing time, the exact selected catalog records,
follow mode, speed, alignment, gap window, laser request and blanking option. The corresponding viewer controls
are locked, except playback controls which leave sync when edited. Other stands remain virtual: they use the same tracking rules, with
different targets when that option is enabled. A selected-only follow session
can leave the other stands waiting. Virtual following stops with the desktop
session; viewing alone never starts or resumes hardware movement.
The real beam follows the Arduino's reported laser output. Heads and target
labels remain visible while the beam is blanked or switched off. Other virtual
stands inherit the same laser request and blanking setting while synced.

The desktop publishes small status snapshots about five times a second on a
worker; the viewer reads them about four times a second through its own local
server. Orbit records are copied only when the catalog changes. The ignored
`.pointer-state.json` and `.pointer-catalog.json` files stay on this computer.
After three seconds without fresh status the viewer marks the connection offline
and hides the beams, then reconnects automatically without changing your scene
mode. Turning sync off restores independent observing/motion settings and the
independent catalog. Local choices such as Single/Array, height, layout, labels
and beam color stay as you set them.

The Arduino reports commanded angles, without position sensors. Sync shows
those reports; mechanical lag, backlash and pointing accuracy remain unmeasured.
Moving beams interpolate between reports with about 250 ms of display delay
for smooth animation. They never extrapolate beyond the latest angles; stopped,
disabled, laser-switch and offline states take effect immediately when received.

## Pointer field

The viewer opens in **Single**, with one pointer at Bremen (53.073635, 8.806422).
**Array** uses a saved-in-session layout, initially **36 pointers** in a 6×6 grid
with 8 m spacing: the emitter centers span 40×40 m. Both modes share the chosen
location and emitter height. The default eye height is **1.7 m** and the default
emitter height is **1.25 m**.

All mounts use the same charcoal-and-silver design. The pan platform rotates
around the stand, and its tilt cradle moves the laser barrel independently.
Synced and simulated servo reports drive both joints, including signed tilt
through the zenith and movement while the beam is blanked. Ideal pointing uses
the target direction for the two joint angles.

- Click the 3D scene, then use **W/A/S/D** or the **arrow keys** to walk.
- **Scroll** to zoom continuously from eye height through the field and region
  to the whole Earth. **Drag** looks around near the ground and orbits farther
  out. **Right-drag** starts free look at any height, including looking up along
  a beam from the field overview. Further drags keep looking freely until a
  Field, Region or Earth shortcut restores orbit framing. You can look almost
  straight up or down without flipping the camera. Walk at **3.2 m/s**, hold
  **Ctrl** to run at **8 m/s**, hold **Shift** to crouch at an eye height of
  **0.9 m**, and press **Space** to jump. Crouching slows walking. Touch users can
  use the zoom buttons, walking arrows, Crouch and Jump buttons.
- Walking remains at ordinary speed when satellite playback is accelerated
  or paused. You cannot walk through the pointer stands; beams are not solid.
- **Ground**, **Field**, **Region** and **Earth** are smooth flight shortcuts
  along the same continuous zoom. The corner **↗** flies out to Earth; **⌂**
  returns to your saved walking position. **↺** returns to the entrance.
  Scrolling or dragging interrupts a flight. Camera movement does not change
  playback, tracking or sync.
- Looking around while wheel zoom settles does not stop the zoom. The final
  inward step settles into walking, carrying your free-look direction with it.
- The optional **Grid** gives the Ground and Field views a scale reference.
  Region and Earth show the bundled coastline map and a distant field marker.
- **Scene** switches between Single and Array. Array remembers its row/column
  counts and spacing when you switch to Single and back. Any rectangular layout
  of up to **100 pointers** is supported. Height and spacing accept positive
  numbers with no fixed upper bound, including spacing below 1 m.
- **Beam color** and **Beam width** under **Scene** apply immediately to every
  beam. The color starts green each time you open the visualizer.
- **Camera FOV** adjusts the vertical field of view at every camera distance.
  It starts at 70°. Type a value between 0° and 180° or use the slider.
- **Indoor mode** surrounds Single or Array with a dark room. Look up from
  Ground to see the phosphorescent ceiling. **Ceiling height** starts at
  3.6 m. Moving the ceiling clears its previous marks.
  **Room transparency** ranges from 0% for opaque surfaces to 100% for clear
  surfaces. **Stop beam at ceiling** starts on. Turn it off to let the beam
  continue through the ceiling while still leaving a trail at the crossing.
  Transparency lets you see the continuation from inside the room.
  **Trail color** starts green and can be changed independently of the laser.
  **Trail width** starts at 170 mm. Both controls update existing marks
  immediately, and trail width is independent of beam width.
  **Trail fade duration** starts at 8 seconds.
  It changes the fade rate for existing marks, including after the beam is
  blanked. The trail joins successive beam positions through slow frames and
  fades smoothly along the stroke. Field view shows the room as a cutaway.
- Type directly into the numbers beside the ceiling height, trail duration and
  beam width sliders to set any positive value. The sliders expand to include
  entered values. These choices last for the current browser session.
- Use **Apply** for row/column counts, spacing, height and location. Height and
  location work in Single too; location is supplied by the desktop while synced.
- Select a pointer from the dropdown, assignments list or scene. Labels and
  paths have separate toggles.

## Closest, second closest, third closest

**Distance rank** is the default assignment mode. With **Servo movement** on,
pointers take the nearest reachable, followable satellites in order, using
**straight-line distance from the array's center** and no duplicate targets.
The full loaded catalog is ranked. Reported target metadata stays available
during a handoff; a target below the ground horizon has no map dot or sky label.

Ranks are compared as satellites move. Each mount checks its own direction and
speed requirements. Short-gap reservations take priority over assigning a newly
closer target, just as in the desktop app. The displayed range is calculated
from each elevated emitter to its satellite, even while its beam is travelling.

Only satellites at or above the **Minimum elevation** qualify (0° by default).
Extra pointers wait if there are too few eligible targets. Manual pins and the
different-target switch are disabled in rank mode. Other modes remain available:
highest elevation, independent nearest targets, holding a target until it sets,
and sharing one satellite.

## Movement

**Servo movement** starts on. It reuses `satellite_tracking.Tracker`,
`controller.Controller` and `simulator.SimulatedTransport`, including the same
one-second coverage/rate lookahead, five-per-second MOVE pacing, acknowledged
commands and short-gap re-entry plan. Pan limits are −134° to +134° for the MS62.
Tilt limits are −85° to +82°, giving full azimuth coverage at 8° and above. Each
axis uses the firmware-equivalent 20 ms acceleration and braking ramp at 600°/s²,
with a default speed of 60°/s.

**Movement** contains speed, gap wait (15 s by default), reference azimuth and
pan direction, plus **Blank while slewing / waiting** (on by default). An
independent simulation assumes its lasers are requested on; acquiring/handoff
and gap moves are dark, with light restored during normal following. These values
come from the desktop while synced. Virtual mounts
start centered. Seeking, changing the catalog/layout/alignment, or reconnecting
starts a new virtual session. Each browser tab has its own virtual controllers.

Servo movement uses 1× playback. Choosing a faster speed automatically uses ideal
beams that point straight at their assigned objects and geometric distance ranks;
returning to 1× restores servo movement if it was on. The movement toggle can also
select ideal beams manually. Walking and camera controls remain independent of
playback.

## Real data and approximation limits

The **Satellite catalog** menu uses the desktop's catalog definitions: Bright,
Active, Stations, Weather, Navigation, Imported and All loaded catalogs. Startup
uses its selected saved view when available. Selecting a view reloads saved
data without changing the desktop's preferences. Sync always uses the desktop's
exact current selection, including in-memory imports and combined catalogs.

Independent **Refresh CelesTrak** downloads the selected source with a two-hour
limit per group, into `.visualizer-orbits.json`. It preserves other viewer groups
and never writes the desktop cache. Import files through the desktop app. A
genuine 242-record CelesTrak snapshot provides an offline fallback when no saved
view is available. Source and orbit epoch appear under **Info → Data**. There
is no automatic external polling.

Positions are computed with the existing **SGP4** dependency and approximate
TEME-to-Earth-fixed GMST rotation, matching the desktop's geometry. WGS84 defines
the ground positions. Background scene objects interpolate **10-second** samples;
the mount tracker propagates its targets directly with the shared Python code.
Normal playback uses a rolling **120-second** window across the full loaded
catalog. Faster playback preloads **600-second** windows with extra lead time.
Both use **10-second** orbit samples. Objects rising during the window are
preloaded, then hidden until they cross the horizon at the displayed time.
Setting objects disappear immediately according to the interpolated position.
All-satellite mode also loads objects that stay below the horizon throughout the
window. There is no display-count cap. Frame generation runs independently of virtual
mount updates. Intermediate distance ranks with servo movement off are
model/interpolation estimates. Servo movement
checks the full catalog about once a second and its current targets five times
a second. Neither mode is measured satellite telemetry or a guarantee that no
short-lived rank change is missed.

Orbit elements more than seven days from the simulated time are flagged in the
Data panel. The viewer still calculates approximate positions from these saved
elements, including offline, if the model can propagate them. Sync keeps the
desktop's observing time and the reported mount direction.
During buffering, the trail retains its stroke without depositing a new mark
at the stopped position. Orbit window updates preserve the stroke. Seeking or
changing the data source starts a fresh stroke.

The shared scene uses local east/up/north geometry to retain precision at
human scale and logarithmic depth for orbital distances. In the walking view
the viewer draws up to **2 km** of each beam. Longer sections become visible as you
zoom out. Satellites remain at their actual computed orbital distances. Beam
width is adjustable in millimetres and grows at distant scales for readability.
An invisible Earth surface at field scale hides beam sections and objects below
the horizon. Beam appearance, Earth lighting and displayed star brightness
are illustrative.

## Data and library credits

- Orbit elements: [CelesTrak GP/OMM](https://celestrak.org/NORAD/documentation/gp-data-formats.php),
  subject to its [usage policy](https://celestrak.org/usage-policy.php).
- Aircraft: [ADSB.lol API](https://www.adsb.lol/docs/open-data/api),
  [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
- Stars: **HYG Stellar Database 4.1**, David Nash / Astronexus,
  [HYG source](https://codeberg.org/astronexus/hyg),
  [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
  The bundled derived subset selects Hipparcos IDs and magnitude ≤4.5, normalizes
  J2000 vectors/velocities and retains names and constellations. See the project's
  `data/README.md`. The viewer uses that existing catalog without a new download.
- Earth outline: [Natural Earth 1:110m land](https://www.naturalearthdata.com/),
  public-domain data, bundled as `data/land.geojson`.
- Renderer: [Three.js r180](https://github.com/mrdoob/three.js/releases/tag/r180),
  bundled locally; see `vendor/THREE-LICENSE.txt` for its MIT license.

## Tests

The geometry, rank assignment and walking tests require Node only for development:

```sh
node visualizer/tests/model.test.mjs
node visualizer/tests/walk.test.mjs
node visualizer/tests/navigation.test.mjs
node visualizer/tests/time.test.mjs
node visualizer/tests/stars.test.mjs
node visualizer/tests/star_scene.test.mjs
node visualizer/tests/aircraft.test.mjs
node visualizer/tests/aircraft_scene.test.mjs
node visualizer/tests/servo.test.mjs
node visualizer/tests/app.test.mjs
node visualizer/tests/scene.test.mjs
python -m unittest discover -s tests -p test_orbit_visualizer.py -v
python -m unittest discover -s tests -p test_viewer_sync.py -v
python tests/gui_viewer_sync_smoke.py
python tests/gui_laser_smoke.py
```

The Python tests use genuine saved orbit fixtures and an isolated loopback
server. They do not download data, change the desktop cache or access hardware.
The Tk smoke check uses saved orbits, demo servos and temporary status files.
The scene tests use the bundled Three.js geometry and materials without a GPU,
checking shared beam color, camera and walker preservation, globe alignment and
geometry cleanup. Navigation tests cover smooth flights,
zoom limits, ground clearance, frame rates, walking and Earth occlusion.

Optional GPU regression (Chrome and Node required): run
`python tests/viewer_render_server.py` in one terminal, then
`node tests/viewer_render_smoke.mjs` in another, from the project folder.
Set `CHROME_PATH` if Chrome is installed elsewhere. The test uses an isolated
headless profile and saved orbits. It checks horizon filtering, satellite
selection, the shared beam color, Earth occlusion, walking and playback controls.
Screenshots are saved under `.review/`. Enter stops the test server. The test
uses local fixtures.
