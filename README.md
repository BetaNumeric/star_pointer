# Star Pointer — star map and calibrated servo control

Control your Arduino Uno, P1 bottom/pan servo and P3 top/tilt servo using
calibrated mount angles, an azimuth/elevation direction, or a star/satellite
selected on an interactive map of your local sky.
This package contains a desktop Python control window, an Arduino sketch,
an offline demo, your calibration data, and automated software tests.

It uses **centre-relative angles**. A command of 0° means the midpoint of the
MS62 pan range or the calibrated centre of the tilt servo.

| Axis | 0° command | Relative range | Operating range (1° inward margin) |
|---|---|---|---|
| P1 pan (Miuzei MS62) | 1500 µs | −135° to +135° (nominal) | **−134° to +134°** |
| P3 tilt | 1470 µs | −86° to +83° | **−85° to +82°** |

P3 0° points at the zenith. With the base in your original orientation,
P1 0° selects the west–east tilt plane. P1 0°, P3 −45° points west at
45° elevation; P1 0°, P3 +45° points east at 45° elevation.
The app converts horizontal sky directions to these mount angles using the
alignment you enter. It calculates bright-star positions offline and satellite
positions from downloaded or imported orbital elements. It does not determine
north automatically, calculate planet positions, or measure actual servo positions.
D3 controls the optional laser through an active-high MOSFET module with 100 Hz PWM.

## Separate 3D walking visualizer

Run `run_visualizer_windows.bat` or `python orbit_visualizer.py` for the separate
browser-based **Orbital Field** simulation. It starts with one pointer and a
walking camera; **Array** expands it to a configurable field of pointers with
metre-scale spacing. Pointers follow the closest, second
closest, third closest, and subsequent above-horizon satellites from real orbit
data, using the desktop tracker and servo motion profile. Use W/A/S/D or arrows
to walk, drag to look or orbit, and scroll to zoom continuously from the ground
to the whole Earth. Corner controls fly out and return to the ground. Open
**Settings / Info → Scene** to edit the field layout or change the shared beam
color and width. Beams start green. The local view shows the pointers and an
optional grid. Region and Earth views use the bundled globe.
**Sync with servo app** mirrors one mount's commanded pose and inherits its
location, clock, selected catalog and follow settings. Connecting selects Single;
Single and Array stay available while synced. The connection is read-only;
the desktop app controls movement. Restart both programs after updating the code.

See the [3D visualizer guide](visualizer/README.md) for launch instructions,
distance-ranking behavior, data/model limits and tests.

## 1. Try the offline demo

Extract the ZIP and open a terminal in the `star_pointer` folder.
You need Python **3.9 or newer**, with Tk support.

```sh
python app.py --demo
```

On macOS/Linux, use `python3` if `python` is unavailable. On Windows,
`py app.py --demo` is also suitable. The demo needs no Arduino or pySerial.
It simulates commanded movement, not physical servo errors, backlash or power.

In demo mode:
1. Wait for `DEMO · Connected`.
2. Click a reachable part of the sky plot, or open **Direction** in
   the right sidebar to enter azimuth 90°, elevation 45°.
3. Click **Aim**. The demo enables its simulated servos automatically.
4. Try **STOP** (or Escape), adjust the target, and click **Aim** again.

The large central sky map and optional **Mount preview** share one target:
editing coordinates or clicking the plot previews a direction, and **Aim**
sends the move.

Both views use teal for the commanded position and amber for the target. The
mount's base pointers show pan even when the beam points straight up. The sky
plot marks an unreachable target in red and disables **Aim**.

The sidebar has **Stars**, **Spacecraft**, **Direction**, **Setup**, and **Aircraft** tabs,
each with its own scroll position. **Direction** combines sky coordinates and
manual mount angles; they update each other and use the same **Aim** button.
One shared **Speed** control stays above the tabs. **Setup** contains alignment, enable
posture and an optional **Activity** log. **Aim**, **Enable/Resume**, **Disable**, and **STOP**
stay visible at the bottom of the window, beside the target/motion status.

The sky map fills the main workspace and grows when you enlarge the window.
Location and time stay across the top; object lists and setup controls scroll
independently in the right sidebar. **Mount preview** is collapsed by default;
click its heading below the tabs to show or hide it. Tab-key navigation reveals
off-screen controls after layout settles; clicking or editing a field leaves
the scroll position alone. Scrolling over a numeric input or closed dropdown
scrolls its page without changing the value. Object lists and the Activity log
scroll within their own areas. Automatic tracking target changes preserve the
open tab and satellite list page.
The map's wheel gesture zooms the map; scrolling the sidebar does not move it.

The map starts with its display checkboxes tucked into **Layers**. Open it to
change objects, labels, paths or distance. One **Legend** below the map uses the
same shapes and colors as its markers and paths; collapse it for more map space.
Hover over an object for details. The map toolbar uses icons for zoom, fit and
full screen; hover or keyboard focus shows their descriptions.

Map motion animates at up to **30 frames/s**, independently of data updates.
Stars and satellites use their recent position snapshots for short, smooth
display motion; prediction stops after **1.5 seconds** without another snapshot.
New aircraft reports ease into place over **0.6 seconds**, without projecting
an aircraft route. The pointer marker smooths the controller's position reports.
Manual times, location/catalog changes, removed objects and disconnected pointer
states update immediately. Aim, following, range lists and data refresh rates
continue to use the original data. Dense satellite catalogs draw dots as one
transparent image while retaining every marker's picking area and annotations.

Click **›** (**F10**) at the map's right edge to hide the right panel and widen
the map. **‹** restores it; location/time and the connection bar stay visible.
The **⛶** icon (**F11**) uses full screen and hides those top bars too; F11
returns to the preceding layout. The footer and **STOP** stay visible in both
modes. Escape always stops
movement/following and exits full screen, or restores the normal layout from an
expanded window. Zoom, pan, layers, selection and active following are preserved
when switching views with the buttons or F10/F11.

Star markers use small, brightness-dependent dots (0.75–2 px radius); satellite
markers are 4×4 px squares. Selection rings remain visible and the larger 9 px
click/hover areas make the smaller markers easy to select.

**Dark mode is the default.** Uncheck **Dark mode** in the top bar for the light
theme. The choice is remembered locally in `.ui.json`. Both themes cover the
controls, lists, map, mount preview and path colors. Switching themes preserves
targets, zoom, selections and layer settings and sends no movement command.

The drawing uses mount-relative axes: P3 0° points up, +P3 at P1 0° points
towards +X, and +P1 rotates the tilt plane towards +Y. It is a schematic of an
orthogonal pan/tilt mount, not a geographic compass or measured laser position.
When disconnected or outputs are off, the commanded beam disappears and the
position is marked unknown; the target can still be previewed.

If Python reports that Tk is missing, install the Tk component for your Python.
The normal python.org Windows installer provides a Tcl/Tk option. On Debian,
Ubuntu, or Raspberry Pi OS desktop: `sudo apt install python3-tk python3-venv`.
A desktop display is required; this GUI does not run on a headless Pi by itself.

On Raspberry Pi, run `sh run_pi.sh` from the installed project. The Pi launcher
opens the satellite controls with the sky map disabled. **Sky map** in the top
bar enables the optional map. **Satellite list** expands manual selection.
Star positions are calculated when the map or the
Stars tab is open. The terminal equivalent is `.venv/bin/python app.py --control-only`.
The launcher writes errors to `.app.log` in the project folder.

For standalone operation on the Pi Zero, see the [phone controller setup](pi_setup/README.md).

### Explore the star map

1. Start with **Bremen (53.073635° N, 8.806422° E)**, enter **Lat °N** and
   **Lon °E**, or choose a city from the location dropdown. Use negative
   latitude for south and negative longitude for west. Valid saved coordinates
   in `.observer.json` take precedence over the Bremen default.
   On Windows, **Use current location** requests one reading from the device's
   native location service and shows the reported accuracy when available.
   The lookup runs in the background; there is no continuous location tracking
   and no IP-location website. Windows may ask for permission. If access is
   denied, check **Settings → Privacy & security → Location**, including access
   for desktop apps. If a fresh location is unavailable, the current coordinates
   are retained. Manual edits made while a lookup is running take precedence.
   Device lookup currently supports Windows; manual coordinates work elsewhere.
2. Leave **Live** checked to use your computer's current clock. Uncheck it to
   enter a UTC date/time as `YYYY-MM-DD HH:MM:SS`. An ISO time with an explicit
   offset is also accepted. UTC avoids daylight-saving ambiguity.
3. Click a star on the map or select it in **Stars**. Search by name, Hipparcos
   number, or constellation; the dropdown filters by full constellation name.
   The list is ordered from brightest to faintest and shows elevation and
   whether the mount can reach the star. Uncheck **Above horizon** to inspect
   stars that are currently below it.
4. Use the mouse wheel or **+ / −** to zoom, drag to pan, and **⊙** to restore
   the whole sky. **Layers → Guides** toggles schematic connections for 12 familiar
   constellations/asterisms. Hover for a star's name and coordinates.
   Under **Layers → Labels**, **Stars** and **Satellites** start unchecked and independently show/hide names on
   the map, including selected-object names. Markers, selection rings, hover
   details and click selection remain available with names hidden.
   **Tracked only** starts checked and shows just the active satellite's name, even with
   the Satellites label toggle off. It follows target changes and clears when following
   stops; it does not label a satellite merely selected for one-shot Aim.
   Choosing Satellites under Labels again restores all names and turns this mode off.
   Star labels remain independent.
   **Paths / range → Distance** starts checked and adds straight-line range in kilometres to
   the followed satellite and visible aircraft. With names hidden, it shows
   just the distance. It follows satellite handoffs; stopping following clears
   the satellite annotation. Aircraft ranges update with each live report.
   **Objects → Satellites** toggles satellite markers, labels, predicted-next markers,
   and orbit paths together. It preserves selection, label/path preferences,
   and ongoing following; the mount's commanded/target markers remain visible.
   **Objects → Stars** hides the entire background star layer, including constellation
   guides. It preserves the label/guide preferences for when stars are shown
   again; satellite markers and device/target directions remain visible.
5. Click **Aim** to move to the selected star's position at the displayed time.

The map is north-up/east-right, with the horizon at the outer circle and zenith
at its center in the full-sky view. The original servo coverage colors remain
visible beneath the stars; expand Mount preview to show the mount alongside it.
Editing numeric coordinates or servo angles leaves star selection and selects
that fixed direction instead.

Live mode refreshes star positions and the selected target preview every
second. It **does not send continuous servo moves**: Aim computes the star's
position again when clicked and sends one direction. A star below the horizon
or outside the calibrated servo coverage cannot be aimed at. Changing location,
time, filters, zoom, or selection sends no movement commands.

The bundled map contains **919 stars down to visual magnitude 4.5** from
[HYG 4.1](https://github.com/astronexus/HYG-Database/tree/main/hyg). It works
offline with Python's standard library; no new package installation is needed.
See [data attribution and license](data/README.md).

Positions include J2000 space motion and precession, using UTC as an
approximation to UT1/TT. They omit atmospheric refraction, nutation and
aberration. Independent checks against Astropy/ERFA geometric AltAz were
within **0.01°** across all 919 stars at six sample dates/locations spanning
1900–2100. This is a prototype calculation, not a precision pointing model;
actual accuracy also depends on location, clock, mount alignment and mechanics.
The chart does not model daylight, weather, obstructions or limiting visibility.

### Live aircraft

**Aircraft** starts checked. Use **Layers → Objects → Aircraft** or **Show live aircraft** in
the **Aircraft** sidebar tab to toggle the layer. It uses the same observer coordinates and requires
**Live** time. Small orange triangles show aircraft above the horizon. Click a
marker or its label to inspect callsign, registration/type, azimuth, elevation,
straight-line distance, altitude and position age. **Aircraft labels** is a
separate toggle, off by default. Zoom, pan and fullscreen work with this layer.
**Distance**, checked by default, adds straight-line aircraft range on the map,
with or without callsigns. Up to 30 aircraft annotations are shown, prioritizing
the selected aircraft and then the highest elevations. Tracked label only
applies to satellite names; aircraft names use Aircraft labels independently.

**Below-horizon dots** starts on in the Aircraft tab. Nearby airborne aircraft
with negative geometric elevation appear as **muted blue-gray dots just outside
the horizon circle**, at their bearing from the observer. These outer positions
show bearing only, rather than a negative-elevation scale. They use the same
radius, age limits, labels, distance and inspection as other aircraft. Use **⊙**
to fit the horizon circle if it is outside the zoomed view. Ground vehicles and
aircraft reported on the ground remain excluded.

**Motion vectors** starts on, with **60 seconds ahead**. Use the Aircraft tab
to choose **5–300 seconds**, or toggle **Layers → Paths / range → Vectors**.
Dashed arrows estimate future sky directions from reported **ground speed and
true ground track**, with constant climb/descent when a vertical rate is available;
otherwise altitude stays fixed. The endpoint accounts for the report's age and
is the chosen time ahead of now. Selecting an aircraft labels its endpoint
`+60s` (or the chosen duration). Clicking an arrow inspects the aircraft too.
The nearest 100 plotted aircraft receive vectors, with the selected one first.
Missing speed/track or stale reports have no vector. The live markers and range
annotations remain observations; the arrows are estimates, without modeling
future turns, route changes, terrain, or an actual flight plan. Motion-field
definitions follow the [readsb feed format](https://github.com/wiedehopf/readsb/blob/dev/README-json.md#aircraftjson-and---json-port).

**Layers → Paths / range → Aircraft** (or **Aircraft paths** in the Aircraft tab) toggles dashed trails
of observed positions from the last **five minutes**. It starts unchecked.
Trails build as live reports arrive and need at least two reports to draw.
They break at gaps longer than 30 seconds and below the horizon, and disappear
when the aircraft's current position becomes stale. History is kept in memory
while aircraft data is active, including when paths are hidden. Turning off both
Aircraft and avoidance, editing location/radius, or switching to manual time
clears that history.

When **Avoid aircraft** is on, hiding aircraft markers keeps live data and
history running for avoidance. Turn off both options to stop those requests.

The default search radius is **100 km**, adjustable from **10 to 250 km**.
Positions come from [adsb.lol's public ADS-B feed](https://www.adsb.lol/docs/open-data/api),
licensed under ODbL 1.0, and refresh in the background every **10 seconds**.
While Aircraft and Live are on, the app sends the configured observer
coordinates to that provider; aircraft data is not saved to disk. Coverage is incomplete and
updates can be delayed; aircraft need a recent position and altitude to appear.
Positions older than **30 seconds** disappear, including during a feed outage.
Location/radius changes or switching to manual time clear the layer. Network
errors pause before retrying, rate limits honor Retry-After, and other HTTP
client errors pause automatic requests until **Retry** is selected.

GNSS geometric altitude is preferred. When only pressure altitude is available,
the inspector marks it **barometric (approx.)**. Sky coordinates/range use WGS84
geometry with observer altitude zero; local terrain and atmospheric corrections
are not modeled. Markers show the last received position without extrapolation;
estimated vectors are a separate display layer. The five-minute trails are
observed history from the current session, rather than a filed future route.

Aircraft are **display only**: selecting them opens their inspector without
changing a servo target. **Aim** is disabled in the Aircraft tab, and aircraft
cannot enter satellite following. Existing satellite following continues when
you inspect aircraft.

### Deep-space probes

Open **Spacecraft → Deep space** for **Voyager 1**, **Voyager 2**, **New Horizons**,
**James Webb**, **JUICE**, and **Europa Clipper**.
Choose your location and Live time (or a UTC date), then press **Load / Refresh**.
This downloads [NASA/JPL Horizons](https://ssd-api.jpl.nasa.gov/doc/horizons.html)
observer ephemerides in the background. No API key or new Python package is needed.

Select a row or a blue diamond on the sky map, then use the usual **Aim** button
for one move, or **Follow** for continuous movement. Selecting or loading a probe
only stages the target. **Follow** requires Live time and enabled/resumed servos.
It uses the same rate limits, acceleration, gap handling, travel blanking and
aircraft avoidance as satellite following. Stop, Disable and Center also cancel
probe following. The two follow sources share one tracker and never command the
mount concurrently. A probe stays in the list when below the horizon; only
above-horizon probes have map markers. Mount limits still apply.

The inspector shows observer range in **AU and kilometres**, scaled to millions
or billions as appropriate, plus one-way light-travel time (including seconds for
nearby spacecraft such as Webb). **Layers → Objects → Deep space** hides the probe layer without
stopping movement. Deep-space labels start off; **Tracked only** and **Distance**
also apply to the followed probe, using AU on the map. Hover and the inspector
always provide the detailed range and light time.

JPL supplies airless **apparent sky directions**, including light-time, aberration,
precession and nutation corrections. These are predicted ephemerides, rather than
live telemetry. Each request covers two UTC days at one-minute intervals. The
app interpolates unit direction vectors between samples to handle north/zenith
crossings, and updates the servos locally. No web requests occur in the servo loop.
The `.deep-space.json` cache is tied to the observing location and table dates;
it can be used offline within that interval. **Load / Refresh** reuses a valid
table downloaded less than an hour ago. Requests to JPL run serially. Expired or
wrong-location tables cannot provide an Aim or continuing Follow; load new data
after changing date/location or reaching the table end. Network failures retain
any valid cached tables and report which probe could not load.
Spacecraft trajectory coverage varies by target and date; an unavailable target
does not prevent the others from loading. Existing Voyager caches remain usable;
**Load / Refresh** adds the four new spacecraft.

These probes have separate JPL identifiers and never enter the CelesTrak/SGP4
catalog or the automatic nearest-satellite ranking. The desktop sky map supports
probe selection and following. The separate 3D viewer can mirror the physical
pointer's reported pose, while its independent catalogs remain Earth satellites.
No Arduino firmware update is needed for this feature.

### Live satellites

1. Install the updated requirements, then restart the app. The new dependency
   is the small **sgp4** orbit propagator; it is already installed in this
   workspace's `.venv`.
2. Open **Spacecraft → Earth orbit** beside **Stars** in the right sidebar. The **Catalog**
   dropdown keeps **Bright satellites** (including the ISS) and adds
   **All active satellites**, **Space stations**, **Weather satellites**, and
   **Navigation satellites** from [CelesTrak's public groups](https://celestrak.org/NORAD/elements/).
   Select a group and click **Update** to download it. Switching catalogs uses
   saved data and does not download anything. **All loaded catalogs** combines
   every group you have downloaded or imported, removing duplicate NORAD
   numbers and using the newest orbit epoch for each object.
   The app retains each catalog in `.satellites.json` for offline use; your
   existing bright-satellite cache is preserved. **Auto refresh** is on by
   default in the desktop app. It refreshes the selected source, or the saved
   CelesTrak sources in **All loaded catalogs**, when due while the app is open
   in Live time. Automatic refresh waits until following ends and is inactive
   in Demo. The checkbox is saved across restarts. **Update** requests the
   same refresh manually. Downloads use CelesTrak's compact CSV format
   and run at most once every two hours **per group** across restarts,
   following the [CelesTrak usage policy](https://celestrak.org/usage-policy.php).
   Network/HTTP failures retain the last good data. Automatic refresh waits
   for the next two-hour interval after a failure. **Import…** accepts CelesTrak OMM CSV/JSON or legacy TLE/3LE
   files into **Imported orbit file**, an offline catalog. The status shows how
   many loaded satellites could be positioned and how many have elements more
   than seven days from the selected time. Older elements can still be used
   offline and are flagged as approximate.
3. Leave **Live** checked for your computer's current time. The map and list
   recalculate positions once per second for the same observer coordinates as
   the stars. Catalogs over 1,000 objects calculate positions in the background;
   the status shows the displayed snapshot's UTC time. Search by name or NORAD
   number; the ISS is pinned first by default. The list shows **200 results per
   page**, with arrow buttons for other pages. Search and column sorting apply
   to the whole loaded catalog. **Above horizon** hides satellites currently
   below the local horizon.
   **Distance km** is the straight-line distance from your configured observer
   location to each satellite (slant range). Click its column heading to sort
   nearest first, or **El °** to sort highest elevation first.
   **Nearest zenith** names the satellite with the highest elevation and shows
   its angular distance from straight overhead (`90° − elevation`).
   **Nearest distance** names the satellite with the shortest straight-line
   range. These can be different satellites. Click either summary button to
   select and reveal that satellite; this only updates the preview.
   Both comparisons use positioned objects in the **loaded catalog**, respect
   **Above horizon**, and are independent of search text and servo reach. With
   that filter off, a winner below the horizon is explicitly labeled. Stale or
   unavailable positions are excluded; an empty comparison disables its button.
   Live comparisons update every second and use the selected time when Live
   is off. Neither pagination nor the map's label limit changes these comparisons.
   The public **All active satellites** group is much broader than Bright,
   but cannot cover literally every known satellite: public orbit data can be
   restricted, unavailable, or lost. Other supported orbit files can extend
   the loaded set. See [CelesTrak's GP data coverage](https://celestrak.org/NORAD/elements/gp-statistics.php).
   With large catalogs, the map shows at most **100 satellite names**, favoring
   the selection, nearest winners, and higher elevations. All above-horizon
   markers remain visible and selectable; zoom or hide **Satellite labels** to
   reduce clutter.
4. Click a purple square on the map or a satellite in the list. Its target
   appears in both previews. Details show slant range, orbit epoch/age, and the
   next geometric pass within 24 hours, including a pass already in progress.
   The dashed purple path previews that pass while the satellite is currently
   above your local horizon. Scroll the sidebar to read
   additional details when using a smaller window.
   **Red short-dashed sections** mark sampled servo-limit or speed-limit gaps;
   other sections keep the selected/nearest path color. The selected pass's
   details report its sampled reachable windows in UTC, using the current
   alignment and **Speed** setting. These are preview samples, not exact
   entry/exit times or a guarantee of continuous physical coverage.
   Check **Layers → Paths / range → Satellites** to show paths for loaded
   satellites currently at or above your local horizon. Other passes use faint purple
   lines; the selected pass keeps its stronger, more detailed line. Satellites
   with unavailable positions or no pass in that window are omitted.
   Visibility follows the map's observer location and time, independent of the
   list's search and Above horizon filters. Paths appear and disappear as
   satellites rise and set, including the selected satellite's path. Objects
   without a current position are hidden. Upcoming passes remain available in
   the selected satellite's details below the horizon.
   The calculation runs in the background and is canceled when disabled or
   when location, chosen time or catalog changes. Live overviews refresh every
   five minutes after a calculation completes; manual time changes refresh
   immediately. Paths appear progressively while larger catalogs are checked.
   Overviews use 10-second samples for up to 1,000 objects and **60-second
   samples for larger catalogs**; very short, grazing passes can be missed.
   Paths are cached and their drawing detail is limited to keep the map
   responsive. The selected satellite retains its finer 10-second pass search.
   Unchecking the option removes the overview while keeping the existing
   selected-pass preview.
   Path colors identify the live comparisons: **blue = nearest zenith**,
   **orange = nearest distance**, and **green = both** when one satellite wins
   both comparisons. These colors follow the same Above horizon setting as
   the two summaries and update when their winners change. They apply to any
   displayed overview/selected path for that satellite. The color legend is
   above the map; labels can be hidden independently of these highlights.
5. Click **Aim** for **one move to the calculated direction at that instant**.
   Aim ends any continuous following session. A fast-moving satellite moves
   away from that fixed direction unless you start following it.
6. For continuous motion, keep **Live** checked, connect and enable the servos,
   then choose a mode under **Continuous following** and click **Start**:
   **Selected satellite**, **Nearest zenith**, or **Nearest distance**. The
   button changes to **Stop** while following is active. Ordinary selection
   and live map updates still send no movement commands until Start or Aim.

Continuous following updates the commanded direction up to five times per
second, waiting for each command acknowledgement. It checks the next second
of orbital positions at quarter-second intervals against servo coverage and
the selected per-axis **Speed**. This also checks rapid pan changes near the
zenith. The mount can take time to acquire a moving target; **Acquiring** and
**Following** describe the estimated commanded pose, with no physical position
feedback or measurement of the laser's pointing accuracy.

Nearest modes choose among above-horizon objects in the whole loaded catalog
that pass the coverage and speed checks. They ignore the list's search and
**Above horizon** filter, and switch targets as the ranking changes. Their
chosen target can differ from the geometric **Nearest zenith/distance** summary,
which does not exclude servo or speed limits.

**Bridge gaps up to** defaults to **15 seconds** (0–60; **0** disables it).
When the current satellite crosses a short servo/speed gap above the horizon,
following keeps that satellite instead of immediately choosing the runner-up.
It commands a reachable point on the far side and waits there if it arrives
early, then resumes when the satellite becomes followable again. The status
shows **Repositioning** or **Waiting at re-entry**, plus the estimated return.
At low speeds it may still be acquiring when the satellite returns. Normal
nearest-target ranking resumes after re-entry.

Re-entry is checked every quarter second within the configured window, with
the existing one-second coverage/speed lookahead. A horizon setting, a longer
gap, unavailable data or a failed re-entry prediction uses the normal fallback.
The wait is tied to the predicted return rather than extended indefinitely.
Selected-satellite mode can also pre-position through a short gap. Changing the
gap setting ends the current session; adjust it before pressing Start again.

An **amber arrowed line** shows the planned slew to a commanded target,
including travel to a re-entry point or a newly chosen satellite. Its endpoint
is circled; the circle remains while waiting at re-entry. The route follows
the independent pan/tilt acceleration and braking model, rather than drawing
a straight shortcut across an unreachable sky slice. It is an estimate from
the reported commanded pose, assuming zero initial velocity, without physical
beam feedback. The remaining route updates as the mount moves and clears
when motion ends or STOP is acknowledged.

During either nearest mode, a **cyan dashed diamond** marks the predicted next
target, and the following panel shows its estimated handoff time in UTC. The
forecast checks the whole loaded catalog over the next **five minutes**, using
five-second samples and the same above-horizon, servo and speed checks as
tracking. Detected handoffs are refined to a one-second bracket. Short
transitions between samples can be missed, and acquisition lag is not modelled;
the forecast is an estimate rather than a scheduled switch. It refreshes in
the background about every 15 seconds or when the target/settings change.

The diamond normally surrounds that satellite's current map position. If it
is currently below the horizon, the diamond instead marks its predicted
handoff position; hover to see which position is shown and the estimated time.
The forecast never sends movement commands or changes the live selection.
Stopping following clears it. With Tracked label only enabled, the next
candidate keeps its diamond but no extra name label.
Forecasts also respect the gap window. While re-entry is reserved, the following
panel shows that return time and the amber slew endpoint replaces the next-target
cue; a skipped short gap is not treated as a handoff.

If the selected satellite reaches a gap or no suitable nearest target exists,
the controller holds its current command and the status shows **Waiting**.
Following remains active and moves again automatically when a suitable target
is available. Click the following **Stop** button, **STOP**, or Escape to cancel
the session and all future tracking moves. Disable, disconnect, one-shot Aim,
manual target/selection edits, or changes to location, time, alignment, catalog
or following mode also end the session. A device pause, command error or stale
orbit/position data ends following; after resolving it, enable/resume as needed
and click Start again. Tracking never enables or resumes the controller itself.

The list and map are **predictions from orbital elements**, not live telemetry.
Above-horizon does not mean visible: sunlight, Earth shadow, daylight, clouds
and obstructions are not modeled. Choosing another time previews the satellite
at that time. Numeric coordinate or servo edits leave satellite selection.
The mount drawing can be expanded beside the full sky plot when needed.

SGP4 produces TEME positions. The app rotates them into an approximate Earth-fixed
frame using GMST, subtracts a sea-level WGS84 observer, then calculates local
azimuth/elevation and range. UTC approximates UT1; polar motion, refraction and
light travel time are omitted. Independent Astropy/ERFA checks across 24 ISS/HST
cases agreed within **0.003°** and **0.1 km**. This verifies the coordinate
conversion. The app warns when an element set is more than seven days from the
selected time and still uses it for estimates. Accuracy can drift with time,
especially after manoeuvres or changes in atmospheric drag. Propagation failures,
below-horizon directions and servo limits still disable Aim.

Selected-pass searches run in the background using 10-second samples, with
horizon crossings refined to under one second. Large-catalog overviews use
60-second samples as described above. Maximum elevations are sampled;
grazing passes shorter than the sampling interval can be missed. Selecting
objects, refreshing data and predicting passes do not send movement commands
or block the controller's heartbeat.

## 2. Wire the Uno

Use direct servo signals, with the PCA9685 shield removed for this version.

| Connection | Destination |
|---|---|
| P1 signal, bottom servo | Uno D9 |
| P3 signal, top servo | Uno D10 |
| Both servo red wires | Regulated external servo supply positive |
| Both servo brown/black wires | External supply negative |
| Uno GND | External supply negative / common ground |
| Uno USB | Computer (powers Uno and carries commands) |

Keep the supply at your tested **5 V**, with enough current headroom for both
servos. A 1 A limit for the pair may cause problems. Size the wiring and supply
for combined peak demand. Do not power the motors from the Uno's 5 V pin or
route their current through thin breadboard jumpers. The Arduino does not
monitor the supply, motor current, physical collisions or actual shaft angles.

Keep the laser off or removed during setup, and secure the base.

### Laser control

For the **IRF520N 140C07 module**, keep `STAR_POINTER_LASER_MOSFET` and
`STAR_POINTER_LASER_PWM` at `1` in `arduino/StarPointer/StarPointer.ino`.
Move the module's SIG lead from D8 to **D3** with power off. For the common
140C07 layout, use the following connections. Check the terminal labels and
confirm VIN connects to V+ with power off before connecting the laser.

| Module connection | Connect to |
|---|---|
| `SIG` | Uno D3, with a 10 kΩ resistor from SIG to GND so it stays low during reset |
| `GND` | External 5 V supply negative, in common with Uno GND |
| `VIN` | Regulated external 5 V supply positive, on its own branch from the supply |
| `V+` and `V−` | Laser positive and negative, respectively |
| `VCC` header pin | Leave open for this test |

This wiring assumes a two-wire **5 V laser module with its own current limiting**.
Use V− as its only return. Run the laser and servos on separate branches from the
external supply, with a common ground. Keep the Uno powered over USB and leave
its 5 V pin disconnected from the external supply. Size the supply for both
servos' peak demand plus the new laser's rated current. Check that the laser
branch stays within its voltage rating while both servos are moving.

Test with an LED and series resistor or a 270 Ω, ¼ W resistor across V+ and V−
in place of the laser. At 100% duty, expect about 5 V across the test resistor
with Laser ON and near 0 V while off or during reset. The resistor draws about
19 mA. The IRF520N's on-resistance is specified at a 10 V gate drive, so a
successful dummy load test only verifies switching at that current. Check the
voltage drop at the module's rated current as well.
For a future WeMos build, use a MOSFET specified for a 3.3 V control signal.
See the [module wiring guide](https://shillehtek.com/blogs/shillehtek-product-manuals/irf520-mosfet-driver-module-arduino-raspberry-pi-esp32-manual)
and [IRF520N datasheet](https://www.infineon.com/part/IRF520N).

For **MOSFET on/off control on D8**, set `STAR_POINTER_LASER_PWM` to `0` before
uploading and wire SIG to D8. To return to the **older direct-wired 3.3 V module**,
disconnect the laser and set `STAR_POINTER_LASER_MOSFET` to `0` before uploading.
In that mode its positive
wire goes to Uno 3.3 V and its negative wire to D8. D8 sinks current when on and
becomes an input with no pull-up when off. The reference Uno R3 specifies 20 mA
per I/O and 50 mA from its 3.3 V pin. Verify your compatible board's ratings.
See the [Uno pinout](https://content.arduino.cc/assets/Pinout-UNOrev3_latest.pdf).

Upload the updated sketch and restart the app. After connecting and enabling
the servos, use the persistent **Laser** button beside **STOP**. It reports
**ON**, **OFF**, or **blanked** (on requested, output temporarily off). Disconnected
status is **—**. The display reflects firmware commands, without an optical sensor.

**Setup → Laser output → PWM duty** adjusts the fraction of each cycle for
which the module gets power. The Uno starts at **20% duty** with the output off.
The slider applies after a short pause in adjustment and never creates an On
request. **100%** supplies steady power. Timer2 generates about 100 Hz on a
16 MHz Uno. The laser's filter can make optical brightness respond differently
from the electrical duty cycle. PWM can still deliver full output during a pulse.

**Setup → Blank while slewing / waiting** starts checked. One-shot Aim and
satellite handoffs stay dark while travelling, then light again at arrival.
Normal following stays lit as the mount makes tracking corrections. Gap
pre-positioning and waiting stay dark until following resumes. Uncheck the
option to keep the requested laser on through these moves and waits.
Arrival means the commanded ramp has completed; physical servo settling is not measured.

Laser starts **off** after boot, enable, reconnect and resume. **STOP**, **Disable**,
centering, app shutdown and the 1.2 s communication timeout turn it off and clear
the on request. It needs an explicit Laser-button click to turn on again.
The 3D viewer inherits the reported laser state and blanking option while synced.

**Setup → Avoid aircraft** starts **off on every launch**, including demo mode.
Turn it on to blank the laser near reported aircraft. **Exclusion radius °** is
an angular radius, adjustable from **0.5° to 30°**, initially **5°**. Pink zones
on the sky map show those angular cones; their size follows zoom. Zones near
the horizon are clipped to the visible sky, including the visible part of a
below-horizon aircraft's cone. Outer aircraft dots remain bearing-only context.
The zones remain visible if aircraft markers are hidden.

Avoidance checks the reported commanded direction and a short **0.3 s** mount
lookahead. Movement commands can assert the laser inhibit before starting a
trajectory into a zone; checking the intervening arcs catches narrow crossings.
Following and servo movement continue while the laser is inhibited. It returns
after the exclusion clears for 0.3 s only if its On request remains set and the
normal slew/wait policy permits it. Manual laser Off, STOP, disable, centering,
reconnect and timeout still cancel the On request.

This option requires **Live** time and a valid aircraft snapshot no older than
**15 s**, with contact positions no older than **30 s**. Missing/stale data or
invalid observer settings inhibit the laser. The feed continues when markers
are hidden, within the Aircraft tab's configured search radius. The footer shows
**Laser: blocked** and the reason; Setup shows the guard status. A confirmed
fresh empty response can clear the inhibit.

This is a prototype display/data-based blanking aid, not a guarantee of aircraft
avoidance. ADS-B coverage is incomplete, reports can be delayed, and the mount
has commanded-angle reports rather than position sensors. Map zones are based
on the received positions, not the speculative motion-vector endpoints.

## 3. Establish a known starting posture

**Enabling a servo at an unknown physical position can cause an immediate
jump.** Speed limiting cannot prevent that first jump: ordinary three-wire
servos do not tell the Uno where their shafts currently are.

Center the MS62 at **1500 µs** before fitting or indexing the pan horn. A centered
installation like the original is suitable if the bracket and wires clear both
ends of the new travel. Leave enough cable slack for the full sweep and check it
with slow manual moves and the laser off. Recheck the heading and pan direction
in **Setup** after fitting the horn.

1. Slowly move P1 to **1500 µs** and P3 to **1470 µs** using your servo test sketch.
2. Check that the tilt points straight up and that the pan is at its measured
   middle position. Keep the mechanism supported when holding signals stop.
3. Upload the new sketch below. It starts with **both signals disabled**.
4. Leave **Setup → Enable posture** at **0°, 0°** and enable only
   if the mount has remained approximately at that posture.

Alternatively, if you know its current calibrated angles, enter those angles
as the **Enable posture** before enabling. This is separate from the aim target,
so selecting a new destination does not change the position used to enable.
Do not force a powered servo by hand. After any
reset, power loss, or manual repositioning, verify the posture again.

## 4. Upload the Arduino firmware

1. Open `arduino/StarPointer/StarPointer.ino` in Arduino IDE.
2. Select **Arduino Uno** and the correct port.
3. Ensure the Arduino **Servo** library is available; install `Servo` through
   Library Manager if the IDE reports `Servo.h: No such file or directory`.
4. Upload. The sketch remains disabled after upload/reset.
5. **Close Serial Monitor and Serial Plotter** before connecting the Python app.
   Only one program should own the serial port.

Baud rate is **115200**. The app waits for startup and checks the firmware
protocol, calibration ID, and limits. It will not enable movement with the old
calibration sketch or a mismatched version.

Upload the updated sketch for PWM (`PANTILT/5`). The matching `PANTILT/4` build
still supports D8 on/off control. Both builds include the independent aircraft
inhibit and use the same calibration and travel limits.

## 5. Install the desktop dependencies and run

From the extracted `star_pointer` folder, create a virtual environment.

Windows (Command Prompt or PowerShell; no activation required):

```powershell
py -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe app.py
```

After setup, you can also double-click **run_windows.bat** (or run
`.\run_windows.bat` in PowerShell). It always uses this project's `.venv`, so a
different system Python installation cannot accidentally hide the pySerial
dependency. `.\run_windows.bat --demo` starts the offline demo.

macOS/Linux:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

The pip dependencies are **pySerial 3.5** and **sgp4 2.27**. Tk is supplied by
your Python/OS, not by requirements.txt. The star map and serial demo also work
without sgp4; satellite controls explain how to install it if missing. Internet
is needed to update satellite elements; propagation uses the cached data locally.

Select the Uno port, leave **Offline demo** unchecked, and click **Connect**.
Common port names are `COM3` on Windows, `/dev/cu.usbmodem...` on macOS,
and `/dev/ttyACM0` or `/dev/ttyUSB0` on Linux. The list refreshes every two
seconds while disconnected, when opened, or when **Refresh** is pressed.
Device descriptions appear beside port names; a single detected port is
selected automatically. With multiple ports, choose the one for your board.
You can still type a plain port name manually, even if detection is empty.
Scans run in the background, preserve your entry, and never open ports or
automatically reconnect the board.

If the list is empty, the message directly below it distinguishes a missing
pySerial installation, an enumeration error, and no devices detected:

- On Windows, use `run_windows.bat` or the explicit `.venv` command above.
  Dependencies installed in one Python environment are not available to every
  Python installation. To list ports using the same environment as the app:
  `.venv\Scripts\python.exe -m serial.tools.list_ports -v`.
- If Arduino IDE and Windows Device Manager also cannot see the port, check the
  USB data cable, connector, and USB port; try connecting directly without a
  hub. Some Uno-compatible boards need a USB–serial driver for their USB chip.
  See [Arduino's detection troubleshooting](https://support.arduino.cc/hc/en-us/articles/4412955149586-If-your-board-is-not-detected-by-Arduino-IDE).
- If a port is listed but cannot be opened, close Arduino Serial Monitor,
  Serial Plotter, and other Star Pointer windows. After reconnecting USB, check
  whether the board has received a different port name before connecting.

## 6. First movements

1. Verify the known starting posture from section 3.
2. Click **Enable** and confirm the displayed starting posture.
3. Use **0.5–2°/s** for the first small moves. The normal software default is 60°/s.
4. Open **Direction**, change one mount angle by 5°, then click **Aim**.
5. Verify the direction and check clearance. Increase the range gradually.
6. Recheck return-to-centre repeatability before attempting astronomical pointing.

The app shows two kinds of values:
- **Target**: the selected destination, previewed before movement.
- **Commanded**: the angle the firmware currently commands during a move.

Neither is a measured shaft position. No feedback is available through these
servo leads. When disabled, the readouts say OFF rather than implying that the
mechanism is still at a known physical angle.

### Controls

| Control | Behaviour |
|---|---|
| Sky plot / Direction inputs | Update the shared target and both previews; do not move |
| Aim / Enter in the target row | End continuous following and send one move at the chosen speed |
| Continuous following → Start / Stop | Start live satellite following or cancel it and hold position |
| Center → Move to center | Ends following and moves directly to P1 0°, P3 0°; keeps the window open |
| Center → Center & close | Moves to center, waits for a centered HOLD status, then disconnects and closes |
| Enable | Enables at the separate starting posture shown in Setup |
| STOP / Escape | Cancels movement and continuous following; holds the current command and keeps the selected target |
| Disable | Stops sending pulses; remembers the last commanded pose for re-enabling |
| Resume | Clears a communication pause; does **not** resume the old trajectory |
| Disconnect / close app | Attempts STOP, then closes the port |
| › / ‹ · F10 | Hide or show the right panel |
| ⛶ · F11 | Toggle a full-screen map and restore the preceding layout |

The **Center** menu stays beside Aim, including in expanded/full-screen views.
Center & close keeps the event loop and heartbeat running while centering, then
exits only after the move acknowledgement and a centered HOLD report. STOP,
Disable, a new manual target or starting following cancels centering and the
pending close. A pause, rejected command, timeout or lost connection also leaves
the window open. Centering requires enabled, unpaused servos; it does not enable
or resume them automatically. The reported center is the board's commanded
pose, without a home sensor or shaft-position feedback.

Ordinary window close still sends STOP and disconnects immediately. Use
**Center & close** explicitly when a reset before exit is wanted, so a routine
close does not start an unexpected movement.

**Speed** accepts **0.5–120°/s per axis**; the default is **60°/s**. Normal
moves accelerate and brake at **600°/s²**, reaching the maximum commanded speed
in about 0.2 seconds when there is enough travel. Commands update every 20 ms,
and tracking retargets preserve the current commanded velocity. The two axes
do not necessarily arrive together. STOP, Disable and the communication timeout
freeze the commanded trajectory immediately instead of applying a braking ramp.
These are command limits: actual servo speed and smoothness still depend on
the servo, gearing, load and supply, with no shaft-position feedback.

### Aim at azimuth/elevation

Enter a horizontal direction in the target row:

- **Azimuth** runs clockwise from north: 0°/360° north, 90° east, 180° south,
  and 270° west.
- **Elevation** is 0° at the horizon and 90° straight up at the zenith.

The plot puts north at the top and east on the right. Its outer circle is the
horizon; the centre is the zenith. The shaded coverage is calculated from the
same operating limits used by the controller. It shows the current commanded
direction and the selected target, matching the mount preview beside it.
Commanded markers are hidden when outputs are off or disconnected.

Click the plot or edit the numeric fields to choose a direction. The servo
target updates automatically. **Aim** sends it at the selected speed and
requires an enabled, unpaused connection. Unreachable directions are rejected
inline. Before using hardware, enable at its known current posture.

#### Set the mount alignment

Sky directions assume a level base and perpendicular pan/tilt axes. The
**Setup → P1=0, +P3 heading (°)** describes the direction of **P1 0° with P3
tilted positively**. The example default is 90° (east), matching your original
base orientation. **P1 turns clockwise** describes the rotation
sense viewed from above. It is unchecked by default, meaning counterclockwise;
verify the actual mechanism rather than relying on the example settings.

To establish the reference, use the existing manual controls to set P1 to 0°
and a positive P3 angle such as +45°. Determine the horizontal direction of
that tilt plane using a landmark with a known azimuth, then enter it as the
reference azimuth. Make a small positive P1 move to check the rotation sense
and set the clockwise option accordingly. Recheck alignment whenever the base
is moved. Changing alignment settings changes the coordinate interpretation
and plot, not the physical servo position.

There is no acknowledgement checkbox. The settings directly define the mapping.
When editing a sky target, changing alignment keeps that sky direction and
recomputes the servo angles. When editing manual servo angles, changing
alignment keeps those angles and updates their sky coordinates. Neither action
sends movement. Use the mount angles in **Direction** to establish or check the alignment.

The plot is a geometric model of the servo travel. It does not account for
obstructions, bracket collisions, an unlevel base, flex, or physical servo
position errors.

#### Sky coverage with the MS62

The pan range is −134° to +134°, a span of 268°. With positive and negative tilt
pointing into opposite sectors, those sectors now overlap and cover every azimuth
at elevations of 8° and above. In an overlap, aiming prefers the pan angle closest
to the current one. A pass may still need to switch tilt direction as it reaches
a pan limit. Following checks the required axis speed and can reposition across
short tracking gaps.

The two sides have different limits near the horizon:

| Tilt side | Lowest reachable elevation |
|---|---|
| Positive P3, up to +82° | 8° |
| Negative P3, down to −85° | 5° |

Below 5° elevation, no direction is reachable. Between 5° and 8°, only the
negative-tilt sector is reachable. The zenith is a special case: every azimuth names
the same point there, so it is reachable with P3 0° and the current pan can be
kept.

## 7. Communication timeout and resets

The GUI sends a heartbeat every 250 ms. It does this from its main event loop,
so a frozen GUI also stops heartbeats. If the Arduino sees no accepted command
or heartbeat for **1.2 seconds**, it performs the steps below. The current move
continues on the Uno until that deadline, even while the GUI is frozen. The
offline demo accounts for that continued commanded movement too.

1. Cancels the remaining movement.
2. Keeps sending the last commanded holding pulses.
3. Latches PAUSED until you explicitly choose **Resume**.

A late heartbeat cannot restart a trajectory. Reconnecting also cancels any
old trajectory and requires explicit resume if the board remained enabled.
The app checks for missing replies and missing command acknowledgements.

**Holding after a timeout assumes the Uno and servo supply remain powered.**
Unplugging USB may remove Uno power; opening or closing a serial port can reset
some boards. A reset always disables outputs. Some servos may release and
others may keep holding after pulses disappear. Software stop/disable is not
an independent physical emergency stop; remove servo power if the mechanism
strains, and support it against falling.

## 8. Calibration and configuration

Your original servo measurements are preserved in `calibration.csv`. For the
active mount, `PAN_POINTS` in the firmware uses the nominal MS62 mapping of
500/1500/2500 µs at −135°/0°/+135°. `TILT_POINTS` uses the measured P3 curve.
The host's `CALIBRATION` uses the same centre-relative points. Both interpolate
between those points and apply a 1° margin at each end. The MS62's operating
range corresponds to about 507–2493 µs. Measure intermediate angles and the
usable endpoints on your installed mount if you need a more accurate curve.

The CSV is a reference export; editing it alone does not change the controller.
To change calibration or margins later:
1. Update the point tables and margins in `StarPointer.ino`.
2. Match `CALIBRATION` and the limit calculation in `controller.py`.
3. Change `CAL_ID` to the same new identifier in both files.
4. Upload the sketch again and restart the app.
5. Recheck in demo, then on hardware with small movements.

Both sides independently reject non-finite numbers and out-of-range targets.
The firmware owns the operating limits, even if a different host sends commands.
Verify usable travel on the assembled mount before using the full range.

## 9. Serial protocol (for later development)

Commands use ASCII lines terminated by LF; CRLF works too. Angles are
centre-relative decimal degrees. Commands are uppercase.

| Command | Purpose |
|---|---|
| `HELLO` | Handshake; stops old motion, turns laser off and pauses enabled servos |
| `PING` | Heartbeat; reply `PONG` |
| `ARM 0 0` | Enable at a known posture; only allowed while disabled |
| `MOVE 5 -5 2 [beam_mode]` | Pan, tilt, maximum speed in °/s (0.5–120), optional beam mode (default 0) |
| `LASER 1 1` | On request and blank-on-slew option, each 0 or 1; on requires enabled, unpaused servos |
| `DUTY 20` | Set the PWM duty (integer 1–100%, `PANTILT/5` only) without changing the on request |
| `BLANK 1` | Change only the blanking option; never changes the on request |
| `INHIBIT 1` | Independent laser inhibit (0/1); preserves movement, beam mode, and the On request |
| `STOP` | Cancel ramp, hold position, clear laser request |
| `HOLD` | Internal tracking wait: stop and blank without clearing the on request |
| `DISABLE` | Remove both servo signals and clear laser request |
| `RESUME` | Clear pause, hold position; laser remains off |
| `STATUS` | Request current commanded state |
| `!` | Disable immediately when received; no newline required, but finish the line before the next command |

Handshake reply:
`READY PANTILT/5 P1-MS62-P3-v1 -134.0 134.0 -85.0 82.0`

Status is sent approximately five times per second:
`STATE mode pan tilt target_pan target_tilt pan_us tilt_us reason laser_requested laser_on blank_on_slew beam_mode laser_inhibited [laser_duty]`

The final `laser_duty` field is present on `PANTILT/5` only.

The four laser flags are 0/1. Beam mode 0 blanks while moving, 1 permits normal
following corrections, and 2 keeps gap repositioning/waiting dark. Blanking is
conditional on `blank_on_slew`; STOP/disable/timeout always turn the output off.
The independent inhibit blanks regardless of that setting and persists through
MOVE, LASER and BLANK commands. Clearing it never creates a new On request.
The host sends each movement and its beam mode atomically in the same command.

Modes: OFF, HOLD, MOVING, PAUSED. Reasons: NONE, TIMEOUT, RECONNECT.
OFF status numbers are bookkeeping, not a physical position. Commands produce
`OK command` or `ERR reason`. Errors do not renew the firmware timeout.

## 10. Tests

Run the automated suite from the project root:

```sh
python -m unittest discover -s tests -v
```

See [tests and validation](tests/README.md) for coverage, optional desktop checks,
firmware test compilation and the limits of simulation. Desktop tests use demo
servos and isolated temporary settings through one shared fixture.

## References

- [Arduino Servo library](https://github.com/arduino-libraries/Servo)
- [pySerial API and port behaviour](https://pyserial.readthedocs.io/en/latest/pyserial_api.html)
- [Python Tkinter](https://docs.python.org/3/library/tkinter.html)
- [Azimuth/elevation convention (Astropy AltAz)](https://docs.astropy.org/en/stable/api/astropy.coordinates.AltAz.html)
- [HYG star catalog and field definitions](https://github.com/astronexus/HYG-Database/tree/main/hyg)
- [USNO sidereal time](https://aa.usno.navy.mil/faq/GAST)
- [USNO altitude/azimuth](https://aa.usno.navy.mil/faq/alt_az)
- [IAU constellation names](https://www.iau.org/IAU/Astronomy-FAQs/Constellations.aspx)
- [Windows native location provider](https://learn.microsoft.com/en-us/dotnet/api/system.device.location.geocoordinatewatcher.trystart?view=netframework-4.8.1)
- [CelesTrak GP/OMM data formats](https://celestrak.org/NORAD/documentation/gp-data-formats.php)
- [SGP4 propagation library](https://pypi.org/project/sgp4/)
- [Astropy satellite coordinate transformations](https://docs.astropy.org/en/stable/coordinates/satellites.html)
- [adsb.lol public aircraft API and license](https://www.adsb.lol/docs/open-data/api)
- [readsb aircraft field definitions](https://github.com/wiedehopf/readsb/blob/dev/README-json.md)

Planet selection can be added on top of these star/satellite map and
sky-direction controls.
