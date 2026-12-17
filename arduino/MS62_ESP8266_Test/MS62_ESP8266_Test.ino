/*
  MS62_ESP8266_Test v1.1 - ONE positional servo, USB Serial calibration.
  Target: ESP8266 WeMos/LOLIN D1. Install ESP8266 Arduino core 3.1.2+.
  Select D1 R1 or D1 R2 & mini to match your physical board, NOT Arduino Uno.
  Uses the Servo library bundled with the ESP8266 board package.

  Signal: GPIO14 (D5 on D1 R1 / D1 R2); NOT Arduino Uno pin 9.
  Servo power: external regulated supply; common ground with D1.
  D1: USB power. Never supply the servo from its 3V3 pin or a GPIO.
  Starts DISABLED at assumed 1500 us. 'on' can jump if shaft is elsewhere.
  First test outside the pan/tilt mechanism, with a small pointer horn only.

  Serial Monitor: 115200 baud; Newline or Both NL & CR. Lowercase commands.
    on / off      enable / disable output (support load before off)
    u 1550        request a pulse width in us, ramped while enabled
    + / -         nudge target by selected step (default 5 us)
    step 1        set nudge size, 1..100 us
    center        request 1500 us; NOT a guarantee of true geometric centre
    range 900 2100 expand/restrict test limits WITHOUT moving the servo
    expand        widen test window by 100 us each side, capped at 500..2500
    stop          cancel movement, keep holding last commanded pulse
    !             disable signal as soon as received, no newline needed
    mark -45.5    save current pulse with an externally MEASURED angle label
    report        CSV of saved measurements (RAM only; lost on reset/upload)
    clear         erase saved marks
    status / help

  Initial command window: 1000..2000 us. Absolute software bounds: 500..2500 us.
  These are candidate TEST limits, not validated physical endpoints for your
  particular MS62 or a guarantee of 270 degrees. Expand gradually and measure.
  Normal Servo.write(degrees) is not used: its 0..180 mapping is misleading
  for a 270-degree servo. Wi-Fi is explicitly off for this baseline USB test.

  No automatic sweep, network server, heartbeat, laser output, or sky tracking.
  A queued ramp continues after USB data stops if the board remains powered;
  STOP cancels it. Endpoints must be established by observation, not stalling.
*/

#if !defined(ESP8266)
#error "Select your ESP8266 WeMos D1 board; this sketch is not for Arduino Uno."
#endif

#include <Arduino.h>
#include <ESP8266WiFi.h>
#include <Servo.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

const uint8_t SERVO_GPIO = 14;
const int ABS_MIN_US = 500;
const int ABS_MAX_US = 2500;
const int CENTER_US = 1500;
const uint32_t TICK_MS = 20;
const int RAMP_US_PER_TICK = 2; // slow pulse ramp; NOT a calibrated angular speed
const uint8_t MAX_MARKS = 32;

Servo testServo;
int lowUs = 1000;
int highUs = 2000;
int currentUs = CENTER_US; // commanded or assumed pulse, never readback
int targetUs = CENTER_US;
int nudgeUs = 5;
uint32_t lastTick = 0;

struct Mark {
  int16_t angleTenths;
  uint16_t pulseUs;
};
Mark marks[MAX_MARKS];
uint8_t markCount = 0;
char inputLine[64];
uint8_t inputUsed = 0;
bool discardLine = false;

void status() {
  Serial.print(testServo.attached() ? F("ON  ") : F("OFF "));
  Serial.print(F("commanded/assumed=")); Serial.print(currentUs);
  Serial.print(F(" target=")); Serial.print(targetUs);
  Serial.print(F(" us | active test limits=")); Serial.print(lowUs);
  Serial.print(F("..")); Serial.print(highUs);
  Serial.print(F(" | outer software bounds=")); Serial.print(ABS_MIN_US);
  Serial.print(F("..")); Serial.print(ABS_MAX_US);
  Serial.print(F(" | nudge=")); Serial.print(nudgeUs);
  Serial.println(F(" us | no physical position feedback"));
}

void help() {
  Serial.println(F("on/off | u 1550 | +/- | step 1 | center | stop | !"));
  Serial.println(F("range 900 2100 | expand | mark -45.5 | report | clear | status | help"));
  Serial.println(F("Start 1000..2000 us. Expand slowly; outer bounds 500..2500."));
  Serial.println(F("range/expand change permission only; they never move the servo."));
  Serial.println(F("Marks are MEASURED angle labels, not calculated positions."));
  Serial.println(F("Copy report before reset/power loss. Wi-Fi OFF."));
}

bool parseInteger(const char *text, int &out) {
  if (!text || !*text) return false;
  unsigned int value = 0;
  for (const char *p = text; *p; ++p) {
    if (*p < '0' || *p > '9' || value > 999U) return false;
    value = value * 10U + (unsigned int)(*p - '0');
  }
  out = (int)value;
  return true;
}

// Angle labels: -360.0..+360.0, one optional decimal place, exact tenths.
// No NaN/Inf, exponent, partial numbers, overflow or silently lost precision.
bool parseAngle(const char *text, int16_t &out) {
  if (!text || !*text) return false;
  int sign = 1;
  if (*text == '-' || *text == '+') {
    if (*text == '-') sign = -1;
    ++text;
  }
  int whole = 0;
  bool digit = false;
  while (*text >= '0' && *text <= '9') {
    digit = true;
    if (whole > 36) return false;
    whole = whole * 10 + (*text++ - '0');
    if (whole > 360) return false;
  }
  if (!digit) return false;
  int tenth = 0;
  if (*text == '.') {
    ++text;
    if (*text < '0' || *text > '9') return false;
    tenth = *text++ - '0';
  }
  if (*text || (whole == 360 && tenth)) return false;
  out = (int16_t)(sign * (whole * 10 + tenth));
  return true;
}

void setTarget(int pulse) {
  if (pulse < lowUs || pulse > highUs) {
    Serial.print(F("Rejected: ")); Serial.print(pulse);
    Serial.print(F(" us is outside ACTIVE limits ")); Serial.print(lowUs);
    Serial.print(F("..")); Serial.println(highUs);
    Serial.println(F("range LOW HIGH or expand changes test permission, not position."));
    status();
    return;
  }
  targetUs = pulse;
  if (!testServo.attached()) {
    currentUs = pulse;
    Serial.println(F("Output OFF: assumed start changed; no movement."));
  }
  status();
}

void disableOutput() {
  testServo.detach();
  digitalWrite(SERVO_GPIO, LOW);
  targetUs = currentUs;
  Serial.println(F("Output OFF. Some servos release; support the mechanism."));
}

void printAngle(int16_t tenths) {
  if (tenths < 0) { Serial.print('-'); tenths = -tenths; }
  Serial.print(tenths / 10);
  Serial.print('.'); Serial.print(tenths % 10);
}

void saveMark(int16_t angle) {
  if (!testServo.attached() || currentUs != targetUs) {
    Serial.println(F("Rejected: enable and wait for ramp and physical settling."));
    return;
  }
  uint8_t index = 0;
  while (index < markCount && marks[index].angleTenths != angle) ++index;
  if (index == MAX_MARKS) {
    Serial.println(F("Mark table full. Copy report, then clear if needed."));
    return;
  }
  if (index == markCount) ++markCount;
  marks[index].angleTenths = angle;
  marks[index].pulseUs = (uint16_t)currentUs;
  Serial.print(F("Recorded MS62/pan,")); printAngle(angle);
  Serial.print(','); Serial.println(currentUs);
}

void report() {
  Serial.println(F("axis,measured_degrees,pulse_us"));
  // Sorted by measured angle; preserve insertion order in RAM.
  bool emitted[MAX_MARKS] = {};
  for (uint8_t n = 0; n < markCount; ++n) {
    int selected = -1;
    for (uint8_t i = 0; i < markCount; ++i) {
      if (!emitted[i] && (selected < 0 || marks[i].angleTenths < marks[selected].angleTenths)) selected = i;
    }
    emitted[selected] = true;
    Serial.print(F("MS62/pan,")); printAngle(marks[selected].angleTenths);
    Serial.print(','); Serial.println(marks[selected].pulseUs);
    yield();
  }
}

void command(char *line) {
  char *tokens[4];
  uint8_t count = 0;
  for (char *p = strtok(line, " \t"); p; p = strtok(NULL, " \t")) {
    if (count == 4) { Serial.println(F("Rejected: too many arguments.")); return; }
    tokens[count++] = p;
  }
  if (!count) return;
  const char *cmd = tokens[0];
  if (!strcmp(cmd, "u") || !strcmp(cmd, "step")) {
    int value;
    if (count != 2 || !parseInteger(tokens[1], value)) {
      Serial.println(F("Rejected: expected one nonnegative whole number.")); return;
    }
    if (!strcmp(cmd, "u")) setTarget(value);
    else if (value < 1 || value > 100) Serial.println(F("Step must be 1..100 us."));
    else { nudgeUs = value; status(); }
    return;
  }
  if (!strcmp(cmd, "mark")) {
    int16_t angle;
    if (count != 2 || !parseAngle(tokens[1], angle)) {
      Serial.println(F("Use mark -45.5: -360..360 degrees, max one decimal place.")); return;
    }
    saveMark(angle); return;
  }
  if (!strcmp(cmd, "range")) {
    int lo, hi;
    if (count != 3 || !parseInteger(tokens[1], lo) || !parseInteger(tokens[2], hi)
        || lo < ABS_MIN_US || hi > ABS_MAX_US || lo >= hi) {
      Serial.println(F("Use range LOW HIGH within 500..2500 us, LOW < HIGH.")); return;
    }
    if (currentUs < lo || currentUs > hi || targetUs < lo || targetUs > hi) {
      Serial.println(F("Rejected: new range must include current AND target pulses.")); return;
    }
    lowUs = lo; highUs = hi;
    Serial.println(F("Test limits changed; no movement caused by range command."));
    status(); return;
  }
  if (count != 1) { Serial.println(F("Rejected: unexpected arguments.")); return; }
  if (!strcmp(cmd, "expand")) {
    if (lowUs == ABS_MIN_US && highUs == ABS_MAX_US) {
      Serial.println(F("Already at outer test bounds. These are NOT verified physical limits."));
    } else {
      lowUs -= 100;
      highUs += 100;
      if (lowUs < ABS_MIN_US) lowUs = ABS_MIN_US;
      if (highUs > ABS_MAX_US) highUs = ABS_MAX_US;
      Serial.println(F("Active test limits expanded; no movement. Approach new limits in small steps."));
    }
    status();
  } else if (!strcmp(cmd, "on")) {
    if (!testServo.attached()) {
      // ESP8266 Servo's fourth parameter sets the first output pulse explicitly.
      testServo.attach(SERVO_GPIO, ABS_MIN_US, ABS_MAX_US, currentUs);
      lastTick = millis();
    }
    status();
  } else if (!strcmp(cmd, "off")) disableOutput();
  else if (!strcmp(cmd, "stop")) {
    targetUs = currentUs; Serial.println(F("Ramp stopped; enabled output still holds.")); status();
  } else if (!strcmp(cmd, "+")) setTarget(targetUs + nudgeUs);
  else if (!strcmp(cmd, "-")) setTarget(targetUs - nudgeUs);
  else if (!strcmp(cmd, "center")) setTarget(CENTER_US);
  else if (!strcmp(cmd, "status")) status();
  else if (!strcmp(cmd, "help")) help();
  else if (!strcmp(cmd, "report")) report();
  else if (!strcmp(cmd, "clear")) { markCount = 0; Serial.println(F("RAM marks cleared.")); }
  else Serial.println(F("Unknown command; type help."));
}

void updateMotion() {
  uint32_t now = millis();
  if ((uint32_t)(now - lastTick) < TICK_MS) return;
  lastTick = now; // no catch-up jump after a delayed loop
  if (!testServo.attached() || currentUs == targetUs) return;
  int difference = targetUs - currentUs;
  if (difference > RAMP_US_PER_TICK) difference = RAMP_US_PER_TICK;
  if (difference < -RAMP_US_PER_TICK) difference = -RAMP_US_PER_TICK;
  currentUs += difference;
  testServo.writeMicroseconds(currentUs);
  if (currentUs == targetUs) Serial.println(F("Ramp complete. Wait for physical settling before marking."));
}

void setup() {
  pinMode(SERVO_GPIO, OUTPUT);
  digitalWrite(SERVO_GPIO, LOW);
  WiFi.persistent(false); // do not write flash just to run a test
  WiFi.mode(WIFI_OFF);
  WiFi.forceSleepBegin();
  delay(1);
  Serial.begin(115200);
  Serial.println();
  Serial.println(F("MS62 ESP8266 calibration v1.1: GPIO14, Wi-Fi OFF, servo signal OFF."));
  help(); status();
}

void loop() {
  // Bounded processing plus delay(1) lets the ESP8266 service background work.
  for (uint8_t n = 0; n < 32 && Serial.available(); ++n) {
    char c = (char)Serial.read();
    if (c == '!') {
      disableOutput(); inputUsed = 0; discardLine = true;
    } else if (c == '\n' || c == '\r') {
      if (!discardLine && inputUsed) { inputLine[inputUsed] = '\0'; command(inputLine); }
      else if (discardLine) Serial.println(F("Input line discarded."));
      inputUsed = 0; discardLine = false;
    } else if (!discardLine) {
      if ((c >= 32 && c <= 126) || c == '\t') {
        if (inputUsed < sizeof(inputLine) - 1) inputLine[inputUsed++] = c;
        else { inputUsed = 0; discardLine = true; }
      } else { inputUsed = 0; discardLine = true; }
    }
  }
  updateMotion();
  delay(1);
}
