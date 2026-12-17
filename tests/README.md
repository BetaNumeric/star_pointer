# Tests and validation

Run commands from the project root with the project Python environment.
All GUI checks use the shared demo fixture in `tests/ui_fixture.py`, with
temporary settings, synthetic data, no hardware port and no network requests.

Checks cover:
- JPL deep-space table parsing, units, UTC/location validity, north/zenith
  interpolation, six spacecraft, expansion of existing Voyager caches, short
  light times, cache reuse, cancellation, partial failures and probe Aim/Follow.
- Python syntax compilation.
- GUI target-entry callbacks checked with Tcl variables (no display required).
- Preview geometry and display checks for shared targets, commanded angles,
  invalid input, disabled outputs, and disconnected/stale states.
- Sky-coordinate round trips, exact reachable boundaries, rotated coverage,
  missing slices, horizon limits, zenith behavior, and no-move target selection.
- Offline star-coordinate checks against saved Astropy/ERFA reference values,
  UTC/offset parsing, both hemispheres and poles, observer validation, live
  star-target updates, and rejection of stars below the horizon or outside reach.
- Zoom/pan projection round trips, pointer-anchored zoom, click-versus-drag
  selection, zoom limits, and preventing map-wheel events from scrolling the app.
- Bremen defaults and saved-location precedence, one-shot background location
  lookup, native-result parsing, permission/timeout errors, and preserving manual
  changes made during a pending lookup. Device readings are mocked in tests.
- Satellite propagation compared to independent Astropy/ERFA reference values,
  both hemispheres/polar observers, modern six-digit catalog numbers, orbit
  age/invalid-element checks, TLE/OMM imports, cached data and download limits.
- Separate catalog caches and update limits, migration of the original Bright
  cache, combined-view deduplication, malformed records, group changes during
  downloads, and concurrent propagation of a shared satellite model.
- Satellite selection and time changes update previews without motion; Aim
  recomputes the current direction and sends one move. Pass searches, stale
  data rejection, download failures and retained cached elements are covered.
- Aircraft checks cover feed timestamps/units, invalid and stale observations,
  WGS84 observer geometry, request pacing/backoff, and discarding results after
  location changes. Tests also cover bounded observed trails, breaks at missing
  reports/horizon crossings, shared range labels and satellite-layer visibility.
  GUI checks cover defaults, path/distance toggles, zoom/theme/fullscreen,
  manual-time clearing, and inspection without changing targets or sending moves.
- Continuous following tests cover selected and nearest modes, acknowledged
  command pacing, coverage/rate checks, waiting and reacquisition, stale data,
  device errors/pauses, and cancellation without automatic resume. Simulated
  controller integration checks retargeted motion and STOP.
- Pass-preview checks cover sampled reachable windows, missing sky slices,
  axis-speed gaps, duplicate endpoints, zenith transitions, red gap drawing,
  and cache invalidation when alignment or speed changes.
- Angular versus physical nearest-satellite comparisons, horizon scoping,
  full-precision ranking, stable ties, empty results, and summary selection
  independent of list search are covered. GUI checks include distance sorting,
  invalid observers, minimum width and selection without a move.
- Independent star/satellite label switches preserve markers and picking.
  Large-catalog name limits keep all visible satellite markers selectable.
  All-pass overviews cover usable catalog entries, ignore stale worker results,
  cancel when disabled, stay within drawing limits and survive zoom changes.
  Full-catalog GUI checks verify the simulated controller keeps its heartbeat
  while overview paths are calculated, without sending movement commands.
- Hiding the star layer clears its guides and picking targets while keeping
  satellites visible. Path highlight colors distinguish the two comparisons,
  including a combined color when the same satellite wins both.
- Theme preferences default to dark, retain valid saved light/dark choices,
  and fall back cleanly on invalid settings. Native Tk checks cover theme
  switching without state/movement changes, resized map geometry, fixed footer
  actions, independent sidebar scrolling and legible dropdown/list colors.
- Interface checks for two-way coordinate updates, rejected inputs, shared
  target/commanded markers, separate enable posture, and explicit aiming.
- Serial discovery tests for delayed devices, empty/error scans, background
  enumeration, manual entries, descriptions, and preserving active connections.
- Python unit tests for calibration, target validation, protocol parsing,
  disconnected operation, resets, missing acknowledgements and timeout recovery.
- The **actual .ino source compiled as host C++**, with mock Arduino/Servo I/O,
  testing bounds, movement, timeout latching, reconnection, malformed input,
  stopping, disabling and timer wraparound.
- An integration test connecting the Python controller to that compiled firmware
  logic, including known pulse outputs at the west/east 45° positions.
- Shared demo/firmware regression tests for continued motion during host stalls,
  stopping at the communication deadline, late heartbeats, and short targets.
- Accelerated motion checks for speed limits, braking, retargeting/reversal,
  endpoint bounds and immediate trajectory stops.
- Laser checks run identical on/off, slew/follow/gap, timeout/reconnect/resume,
  STOP and pending-command scenarios against the demo and the compiled sketch.
  Native GPIO assertions check OUTPUT/LOW when on, INPUT/no pull-up when off,
  and no HIGH writes to D8. The Uno sketch is also compiled with the AVR toolchain.
- Viewer synchronization checks for catalog identity, asynchronous publication,
  stale/disconnected state, exact reported poses, read-only HTTP routes and
  catalog switching without changing desktop preferences. Virtual mounts are
  compared against the desktop controller, including acceleration, distinct
  targets, missing slices and gap reservations. JavaScript checks exercise the
  actual sync controls with an in-memory DOM and RPCs, including reconnection,
  restoring settings and recorded-time changes. Scene checks also cover the
  Single default, Single/Array switches during sync, immediate surface changes,
  shared location/height, late catalog responses and optional-map failures.
  Terrain tests use real Three.js materials/geometry to check the grass surface,
  absence of parking markings, preserved walking state and disposed resources.
- An AVR/Uno toolchain compile of the sketch.

No physical Uno or servos were available, so hardware timing and pointing
accuracy remain untested. Upload and check the sketch on your actual board.
The desktop GUI and both simultaneous views were exercised in offline demo
mode on Windows, including a single-click Aim, expandable setup, a fixed Stop
button, and the minimum window width. Offline demo mode is included for your
own UI check.

Run the Python tests with:

```sh
python -m unittest discover -s tests -v
```

For the optional desktop stress test (simulated servos, historical fixture
data, no downloads or hardware-port access):

```sh
python tests/gui_path_smoke.py
```

It calculates many pass paths while repeatedly redrawing star labels, checking
that the UI stays responsive and the controller heartbeat does not time out.

For the optional desktop theme/layout check, using temporary preferences and
simulated servos:

```sh
python tests/gui_theme_smoke.py
```

For smooth map motion with 1,500 synthetic satellites, retained markers and
picking, animation timing, fixed manual dates and the controller heartbeat:

```sh
python tests/gui_sky_motion_smoke.py
```

`test_sky_motion.py` also checks azimuth wrap, overhead passes, stale samples,
aircraft transitions and agreement with independent SGP4 samples between updates.

For the collapsed Layers section, wrapping visual legend, panel chevron and
full-screen map check, including F10/F11/Escape, preserved observer controls,
layout restoration, map/tracking state and the persistent STOP control:

```sh
python tests/gui_map_modes_smoke.py
```

For settings interaction regressions, including wheel routing, keyboard
navigation, independent tab scrolling, the collapsed preview and background
tracking without tab changes:

```sh
python tests/gui_settings_smoke.py
```

For predicted next-target markers, handoff timing, label modes, theme changes
and clearing the forecast on STOP:

```sh
python tests/gui_forecast_smoke.py
```

For short-gap pre-positioning and waiting, reacquisition of the same satellite,
the planned slew overlay and clearing reservations with STOP:

```sh
python tests/gui_gap_smoke.py
```

For default labels/speed, the persistent Center menu, centering cancellation,
confirmed center-and-close and ordinary immediate shutdown:

```sh
python tests/gui_centering_smoke.py
```

For the aircraft layer, using synthetic data and demo servos without network
requests or changes to saved preferences:

```sh
python tests/gui_aircraft_smoke.py
python tests/gui_aircraft_prediction_smoke.py
python tests/gui_aircraft_avoidance_smoke.py
```

The prediction check covers differently colored below-horizon context dots,
constant-motion vectors and time controls, forecast horizon crossings, clicking
arrows without staging an aim, themes, and clearing when live time is disabled.
`test_aircraft_prediction.py` checks motion-field parsing, knots/vertical-rate
units, report age, dateline/poles and missing/stale data.

Aircraft avoidance checks cover its disabled default, angular boundaries and
zenith/wrap geometry, crossings between samples, pre-move inhibition, radius
changes, stale/manual-time blanking, keeping data active with hidden markers,
STOP preserving Off and the viewer's reported output. The shared demo/native
firmware tests verify the separate inhibit survives MOVE/LASER/BLANK, can
supersede pending commands, and cannot re-arm a canceled On request.

For the desktop-to-viewer link using real Tk, demo servos and genuine historical
orbit fixtures (with isolated observer time, preferences and status files):

```sh
python tests/gui_viewer_sync_smoke.py
python tests/gui_laser_smoke.py
node visualizer/tests/servo.test.mjs
node visualizer/tests/app.test.mjs
node visualizer/tests/scene.test.mjs
```

`python tests/gui_probes_smoke.py` checks the native **Spacecraft → Deep space**
list with six recorded JPL spacecraft tables and demo servos. It covers explicit
loading, selecting all new targets without movement, map picking, near/far range
and light time, Voyager/JUICE Aim and Follow, below-horizon and
servo limits, label/layer controls, themes, location invalidation, the aircraft
inhibit hook and viewer publication. It uses no hardware or network requests.

For the C++ tests and actual-firmware integration test, on a system with g++:

```sh
g++ -std=c++11 -Wall -Wextra -Werror -Itests tests/firmware_test.cpp -o tests/firmware_test
g++ -std=c++11 -Wall -Wextra -Werror -Itests tests/firmware_runner.cpp -o tests/firmware_runner
./tests/firmware_test
python -m unittest discover -s tests -v
```

The native tests look for `tests/firmware_runner.exe` on Windows and
`tests/firmware_runner` on other platforms; they are skipped if that executable
is absent. The runner executes firmware loops throughout elapsed time, including
host stalls. Test shims are only in `tests/`; Arduino IDE uses the real Servo
library.
