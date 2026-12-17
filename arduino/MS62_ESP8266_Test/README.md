# MS62 servo testing on a WeMos D1 (ESP8266)

A one-servo USB Serial test and calibration sketch for your Miuzei MS62 270°
servo. It adapts the earlier Uno test to ESP8266 pins, its bundled Servo
library, and ESP8266 background processing. It does not change your existing
Uno firmware or Python controller.

## v1.1: continuing beyond a 2100 us test window

The original sketch already had outer bounds of **500–2500 µs**. If `status`
shows an active limit of 2100, that is the selected test window, not a measured
physical endpoint. Version 1.1 now displays both ranges clearly, gives detailed
rejection messages, and adds **`expand`**. This widens the active window by
100 µs at each end (capped at 500–2500), without moving the servo.

Your observation of about 220° across 500–2100 µs is consistent with roughly
275° across 500–2500 µs **if** the pulse-to-angle relationship stays similar.
That is an estimate, not a guarantee or a reason to force the servo further.

To continue testing the upper side after the shaft is at a known 2100 µs
position, use:

```text
range 500 2200
step 10
+
```

Each `+` requests just 10 µs more, with the existing gradual ramp. Pause to
observe between commands. `expand` is an alternative way to raise the upper
permission from 2100 to 2200. Neither command moves the shaft by itself.

If you previously already sent accepted commands above 2100 and the shaft
**stopped moving**, that is different: don't keep increasing to chase 270°.
Return toward the middle and investigate an endpoint, current limiting or the
actual model/travel. If the command was **rejected**, it was a software window.

The initial active window still resets to 1000–2000 µs after upload/reset.
Outputs still start off, at an assumed 1500 µs. Don't send `on` expecting it to
remember a previous 2100 µs physical posture. If that posture is known and
unobstructed, while OFF send `range 500 2200`, then `u 2100`, then `on` to
establish the assumed starting pulse without commanding a jump to centre.
Otherwise start unloaded with room for the first neutral movement.

### Why out-of-range commands may damage an unmounted servo

An ordinary positional servo compares its internally measured shaft position
with the position implied by the pulse width. It drives the motor to reduce
that error. Some servos clamp/ignore extreme inputs, but that is model-specific
and must not be assumed. A servo may keep applying torque against its own
internal stop even with nothing attached to its horn. Consequences can include
high current, heating of the motor/driver, and damaged gears or stops.

The GPIO signal is still the same 3.3 V amplitude: changing pulse width is not
applying a higher voltage. The concern is the motor's response to the requested
position. Stop and command back towards the middle if further input produces
no further rotation, straining, heat or an abrupt current increase. `stop`
holds the existing command and may keep it straining; `off` removes pulses,
but removing external motor power is the reliable way to stop applied torque.

The sketch cannot sense these conditions. It keeps the outer 500–2500 µs
window because we have no verified basis to widen it, and your current
measurement does not yet suggest that this is needed.

## What changes from the Uno?

- Use **GPIO14**, normally labelled **D5**, instead of Uno D9. Both the original
  D1 R1 and D1 R2 variants map D5 to GPIO14. Some original boards also expose
  the same GPIO on D13: these are not separate outputs. The sketch uses the
  numeric GPIO14 explicitly, independent of board-specific D labels.
- Select the correct **ESP8266 D1 board** in Arduino IDE, not Arduino Uno.
- Use `Servo.h` bundled with the ESP8266 core. No replacement serial protocol
  is needed for a digital hobby servo.
- Wi-Fi is off for this first test. No credentials, hotspot or web interface.
- `delay(1)` lets the ESP8266 service background work/watchdog. The program
  doesn't busy-wait or bit-bang servo pulses.
- GPIO logic is **3.3 V**. Many servos accept that signal; acceptance by this
  particular MS62 has not been verified. The servo still uses external power.

## Wiring — one servo only

Keep the servo outside the pan/tilt mechanism for the first test. Secure its
body and use only a small horn/pointer. Leave the laser off/removed.

| Connection | Destination |
|---|---|
| Servo signal (usually orange/yellow/white; check its cable) | D1 **D5 / GPIO14** |
| Servo positive (usually red) | External regulated supply positive |
| Servo ground (usually brown/black) | External supply negative |
| D1 GND | External supply negative / servo ground |
| D1 USB | Your computer |

Start with the same **regulated 5 V** supply used for your other tests, if
consistent with the voltage label/manual of your actual MS62. Provide current
headroom for one large servo and adequate wiring; the code does not measure
motor current. Do not power the servo through a GPIO, the D1's 3V3 pin, USB
connector, or onboard regulator. No external servo-supply positive needs to
connect to the D1: USB powers the board; only the grounds are shared.

**Do not apply 5 V to an ESP8266 GPIO.** If the servo doesn't recognise the
3.3 V signal, first check the pin and common ground. A one-way 3.3-to-5 V logic
buffer (for example an appropriately wired 74AHCT buffer) is a possible next
step. Don't improvise by feeding 5 V back into the D1 signal pin.

A familiar Uno-shaped outline does not mean Uno electrical compatibility.
Don't attach the old servo shield for this direct-pin test.

## Arduino IDE setup

1. Open Arduino IDE Preferences and add this Additional Boards Manager URL:
   `https://arduino.esp8266.com/stable/package_esp8266com_index.json`
2. In Boards Manager install **esp8266 by ESP8266 Community** (3.1.2 or later).
3. Select the board matching your PCB:
   - Original D1: **LOLIN(WeMos) D1 R1**.
   - D1 R2: **LOLIN(WEMOS) D1 R2 & mini**.
   If unsure, inspect its revision marking. A photo of both sides can identify it.
4. Open `MS62_ESP8266_Test/MS62_ESP8266_Test.ino` (this folder's sketch).
5. Select the correct serial port, Verify, and Upload. The sketch emits no servo
   pulses until you send `on`.
6. Open Serial Monitor at **115200 baud**, **Newline** or **Both NL & CR**.

The upload needs the ESP8266 core's Servo library, not the AVR-only Arduino
Servo package. If you see an unsupported architecture error, check the board
selection and which Servo library the IDE selected. Reinstalling the ESP8266
board package may help; don't install ESP32Servo for an ESP8266.

A brief burst of unreadable text immediately at reset can be the ESP8266 boot
log (different baud rate). The sketch's subsequent text should be readable.
Closing/reopening Serial Monitor may reset the board; marks are then lost.

## First test

Send each line separately:

```text
status
on
u 1550
u 1500
u 1450
u 1500
```

Wait for **Ramp complete** and physical settling between commands. First
`on` can jump straight to 1500 µs if the shaft is elsewhere: speed limiting
cannot avoid that unknown-position jump. Start unloaded with clearance.

The Servo library produces the continuing pulses. The sketch ramps changes
by 2 µs per 20 ms (~100 µs/s). Moving 1500 -> 2000 takes about 5 seconds.
This is a pulse ramp, not calibrated degrees per second, and doesn't guarantee
smooth physical movement if the servo has backlash or deadband.

`1500` is a conventional electrical neutral, not a measured mechanical zero.
Don't assume that the old P1 calibration or pulse-to-angle conversion applies
to the new servo. `Servo.write(270)` is not used: Servo's angle API maps its own
0–180 scale and does not establish the physical travel of a 270° model.

## Find the endpoints gradually

The initial accepted window is deliberately only **1000–2000 µs**. This will
not exercise the advertised full travel of a typical 270° servo.

1. Test the middle first. Check for jitter, heating, current limiting and strain.
2. Approach 1000 and 2000 gradually. Test return-to-neutral repeatability.
3. Expand the permitted window with, for example, `range 900 2100`.
4. Move towards the new limits while watching the horn, wiring and supply.
5. Repeat with small expansions only if movement stays free.

**500–2500 µs is the sketch's outer candidate test window, not a verified safe
range for your particular servo.** Check the supplied MS62 documentation, and
never force a full advertised angle or push against a stop. `range` changes the
limits only; it never moves the servo. The new range must contain both current
and target pulses. There is no automatic full sweep.

Use `stop` to cancel a ramp and retain holding pulses. Use `off` or `!` to
remove pulses; support the mechanism if it goes slack. If it strains, turn off
the external servo supply. Software can only stop at the command level.

The output remains active at the last command until disabled or reset. This
standalone tester has **no heartbeat timeout**: it is not the previous desktop
controller firmware. A queued ramp can continue if USB data stops while the
board remains powered.

## Commands

| Command | Action |
|---|---|
| `on` | Enable at current assumed pulse; starts at 1500 µs after reset |
| `off` | Remove servo pulses; some servos release, others may keep holding |
| `u 1600` | Request a pulse; gradual movement while enabled |
| `+` / `-` | Nudge target by 5 µs initially |
| `step 1` | Set fine nudge to 1 µs (allowed: 1–100) |
| `center` | Request 1500 µs within the current allowed range |
| `range 900 2100` | Change test limits; outer bounds 500–2500 µs |
| `expand` | Widen active limits by 100 µs each side, capped at 500–2500; no movement |
| `stop` | Cancel ramp and keep holding current commanded pulse |
| `!` | Disable when the byte arrives; no Enter needed; finish with a newline before another command |
| `mark -45.5` | Record current pulse with externally measured angle (one decimal place) |
| `report` | Print all marks as CSV sorted by angle |
| `clear` | Erase marks in RAM |
| `status` / `help` | Show command state / help |

With output off, `u N`, `+`, `-` and `center` only stage the assumed initial
pulse; they do not physically move anything. `on` then applies that pulse
immediately. Use this only when the actual posture and clearances are known.
The status pulse is always a command or assumption, **never measured feedback**.

## Measure a fresh pan calibration

1. Move to 1500 µs and let the servo settle.
2. Pick a reference direction for the pointer and call it **0° relative**.
   This can be where 1500 µs puts it; it need not be geographic north.
3. Put a large printed protractor/angle scale around the rotation axis.
4. Move in small pulse increments to chosen physical angles. View from directly
   above to avoid parallax. Use `mark` only after the pointer is at the measured
   angle. The sketch does not infer an angle from pulse width.
5. Measure both sides, for example −120, −90, −45, 0, +45, +90, +120 degrees,
   plus the actual usable endpoints. These are goals, not promised travel.
6. Revisit several marks from both directions to assess backlash/repeatability.
7. Send `report` and copy the output before reset or power loss. Up to 32 marks
   are stored in RAM; repeating the same angle replaces that angle's pulse.

Example (illustrative only; these are NOT your MS62 calibration values):

```text
mark 0
u 1600
step 1
+
```

Once your externally measured pointer reaches, say, +15.5°, send `mark 15.5`.
Keep a consistent sign convention. Pulses increasing need not mean clockwise
in your assembled mechanism; note the direction along with the CSV.

The old 180° servo's raw scale used 90° at centre. A nominal 270° servo would
have 135° at centre on a 0–270 scale. Avoid that naming confusion by reporting
centre-relative measured angles directly.

## Effect on sky coverage

If the new pan servo really gives a continuous usable span over 180°, the two
over-the-top tilt branches can collectively cover all azimuths. Its additional
travel provides overlap; the top servo still limits low-elevation access.
This does not guarantee that every satellite pass is mechanically trackable
through zenith without a transition, nor that the brackets clear the full range.

The Uno controller now uses a nominal 500–2500 µs MS62 curve for P1. See the
[main setup instructions](../../README.md) for the operating limits and how to
refine the curve with your own measurements.

## Verification

See `VALIDATION.md` for the checks performed. No physical MS62 or D1 was
available; verify the code in Arduino IDE and start with unloaded small moves.

## Primary references

- ESP8266 core libraries (Servo and 3.3 V signal considerations):
  https://arduino-esp8266.readthedocs.io/en/stable/libraries.html
- GPIO numbering / background processing:
  https://arduino-esp8266.readthedocs.io/en/stable/reference.html
- Core installation:
  https://arduino-esp8266.readthedocs.io/en/stable/installing.html
- D1 R1 pin map:
  https://github.com/esp8266/Arduino/blob/3.1.2/variants/d1/pins_arduino.h
- D1 R2 pin map:
  https://github.com/esp8266/Arduino/blob/3.1.2/variants/d1_mini/pins_arduino.h
- ESP8266 Servo API, including explicit initial-pulse attach:
  https://github.com/esp8266/Arduino/blob/3.1.2/libraries/Servo/src/Servo.h
- Servo endpoint behaviour and varying pulse/angle relationships:
  https://www.pololu.com/blog/17/servo-control-interface-in-detail
- Arduino Servo API warning about high current beyond endpoints:
  https://github.com/arduino-libraries/Servo/blob/master/docs/api.md
- Mechanical damage when driving beyond travel:
  https://learn.sparkfun.com/tutorials/hobby-servo-tutorial/a-handful-of-distinctions
