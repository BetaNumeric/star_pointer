/*
  StarPointer - accelerated calibrated controller with an independent laser inhibit.
  P1 pan -> D9; P3 tilt -> D10; external servo power and common ground.
  Uses direct RC servo signals, NOT the PCA9685 shield.

  All angles in commands are degrees relative to each servo's center.
  P1: Miuzei MS62 nominal 270-degree curve. P3: user calibration, 2026-11-08.
  Boot/reset: outputs disabled. ARM can move immediately to its supplied angles
  because there is no external position feedback. Establish posture first.
  1 degree inward margin at each calibrated endpoint; no extrapolation.

  Valid PING/commands must arrive within 1200 ms while enabled. A timeout
  freezes commanded motion and keeps holding pulses; RESUME is explicit.
  This is a software communication timeout, not a hardware emergency stop.
  D3 drives the active-high MOSFET with 100 Hz PWM. Set STAR_POINTER_LASER_PWM
  to 0 for on/off on D8, or STAR_POINTER_LASER_MOSFET to 0 for the older
  direct-wired 3.3 V laser on D8. See README.md before changing the wiring.
  Laser starts off and is cleared by STOP, DISABLE, reconnect and timeout.
*/
#include <Servo.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

#ifndef STAR_POINTER_LASER_MOSFET
#define STAR_POINTER_LASER_MOSFET 1
#endif
#ifndef STAR_POINTER_LASER_PWM
#define STAR_POINTER_LASER_PWM 1
#endif
#define LASER_PWM_ENABLED (STAR_POINTER_LASER_MOSFET && STAR_POINTER_LASER_PWM)

const char CAL_ID[] = "P1-MS62-P3-v1";
const byte PINS[2] = {9, 10};
#if LASER_PWM_ENABLED
const byte LASER_PIN = 3;  // OC2B on the Uno R3
const unsigned long LASER_PWM_TICKS = (F_CPU + 51200UL) / 102400UL;
static_assert(LASER_PWM_TICKS >= 50 && LASER_PWM_TICKS <= 256, "Timer2 cannot produce 100 Hz at this clock.");
byte laserDuty = 20;
#else
const byte LASER_PIN = 8;
#endif
struct CalibrationPoint { int degrees; int pulseUs; };
const CalibrationPoint PAN_POINTS[] = {{-135, 500}, {0, 1500}, {135, 2500}};
const CalibrationPoint TILT_POINTS[] = {
  {-86, 550}, {-80, 620}, {-45, 990}, {0, 1470}, {45, 1980}, {80, 2330}, {83, 2400}
};
const CalibrationPoint *const CALIBRATION[2] = {PAN_POINTS, TILT_POINTS};
const byte POINT_COUNT[2] = {sizeof(PAN_POINTS)/sizeof(PAN_POINTS[0]), sizeof(TILT_POINTS)/sizeof(TILT_POINTS[0])};
const int MIN_PULSE_US[2] = {500, 544};
const int MAX_PULSE_US[2] = {2500, 2400};
const float MARGIN_DEG = 1.0f;
const uint32_t LINK_TIMEOUT_MS = 1200;
const uint32_t TICK_MS = 20;
const uint32_t REPORT_MS = 200;
const float MIN_SPEED_DPS = 0.5f;
const float MAX_SPEED_DPS = 120.0f;
const float ACCELERATION_DPS2 = 600.0f;
Servo servos[2];
float currentAngle[2] = {0, 0};
float targetAngle[2] = {0, 0};
float velocityDps[2] = {0, 0};
float speedDps = 8.0f;
bool enabled = false;
bool paused = false;
bool handshake = false;
bool laserRequested = false;
bool laserOn = false;
bool laserInhibited = false;
bool blankOnSlew = true;
byte beamMode = 0; // 0: blank while moving; 1: following; 2: blank through a gap/wait
const char *pauseReason = "NONE";
uint32_t lastContact = 0;
uint32_t lastTick = 0;
uint32_t lastReport = 0;
char inputLine[80];
byte inputUsed = 0;
bool discardLine = false;

float lowerLimit(byte axis) { return CALIBRATION[axis][0].degrees + MARGIN_DEG; }
float upperLimit(byte axis) { return CALIBRATION[axis][POINT_COUNT[axis]-1].degrees - MARGIN_DEG; }

bool inRange(byte axis, float value) {
  return isfinite(value) && value >= lowerLimit(axis) && value <= upperLimit(axis);
}

int calibratedPulse(byte axis, float degrees) {
  const CalibrationPoint *points = CALIBRATION[axis];
  // Defensive clamp; commands themselves are rejected if outside limits.
  if (degrees <= points[0].degrees) return points[0].pulseUs;
  for (byte i = 1; i < POINT_COUNT[axis]; ++i) {
    const CalibrationPoint &a = points[i-1], &b = points[i];
    if (degrees <= b.degrees) {
      float fraction = (degrees - a.degrees) / (b.degrees - a.degrees);
      float pulse = a.pulseUs + fraction * (b.pulseUs - a.pulseUs);
      return (int)(pulse + 0.5f);
    }
  }
  return points[POINT_COUNT[axis]-1].pulseUs;
}

bool moving() {
  return enabled && !paused && (currentAngle[0] != targetAngle[0] || currentAngle[1] != targetAngle[1]
                              || velocityDps[0] != 0 || velocityDps[1] != 0);
}

void driveLaser(bool on) {
#if LASER_PWM_ENABLED
  if (on && laserDuty < 100) {
    // Leave the port latch low when handing D3 back to Timer2. That way
    // disconnecting the compare output later drops D3 straight to LOW.
    if (!(TCCR2A & _BV(COM2B1))) digitalWrite(LASER_PIN, LOW);
    OCR2B = (LASER_PWM_TICKS * laserDuty + 50) / 100 - 1;
    TCCR2A |= _BV(COM2B1);
  } else {
    // Disconnect the timer for a steady output, including an immediate OFF.
    TCCR2A &= ~_BV(COM2B1);
    digitalWrite(LASER_PIN, on ? HIGH : LOW);
  }
#else
  if (STAR_POINTER_LASER_MOSFET) {
    digitalWrite(LASER_PIN, on ? HIGH : LOW);
    pinMode(LASER_PIN, OUTPUT);
  } else {
    digitalWrite(LASER_PIN, LOW);
    pinMode(LASER_PIN, on ? OUTPUT : INPUT);
  }
#endif
}

void updateLaser() {
  bool blank = blankOnSlew && (beamMode == 2 || (beamMode == 0 && moving()));
  bool on = enabled && !paused && handshake && laserRequested && !blank && !laserInhibited;
  if (on == laserOn) return;
  driveLaser(on);
  laserOn = on;
}

void stopMotion() {
  targetAngle[0] = currentAngle[0];
  targetAngle[1] = currentAngle[1];
  velocityDps[0] = velocityDps[1] = 0;
}

void disableOutputs() {
  laserRequested = false;
  beamMode = 0;
  stopMotion();
  for (byte a = 0; a < 2; ++a) {
    servos[a].detach();
    digitalWrite(PINS[a], LOW);
  }
  enabled = false;
  paused = false;
  pauseReason = "NONE";
  updateLaser();
}

void emitStatus() {
  updateLaser();
  Serial.print(F("STATE "));
  if (!enabled) Serial.print(F("OFF"));
  else if (paused) Serial.print(F("PAUSED"));
  else if (moving()) Serial.print(F("MOVING"));
  else Serial.print(F("HOLD"));
  for (byte a = 0; a < 2; ++a) { Serial.print(' '); Serial.print(currentAngle[a], 3); }
  for (byte a = 0; a < 2; ++a) { Serial.print(' '); Serial.print(targetAngle[a], 3); }
  Serial.print(' '); Serial.print(calibratedPulse(0, currentAngle[0]));
  Serial.print(' '); Serial.print(calibratedPulse(1, currentAngle[1]));
  Serial.print(' '); Serial.print(pauseReason);
  Serial.print(' '); Serial.print(laserRequested ? 1 : 0);
  Serial.print(' '); Serial.print(laserOn ? 1 : 0);
  Serial.print(' '); Serial.print(blankOnSlew ? 1 : 0);
  Serial.print(' '); Serial.print((int)beamMode);
  Serial.print(' '); Serial.print(laserInhibited ? 1 : 0);
#if LASER_PWM_ENABLED
  Serial.print(' '); Serial.print((int)laserDuty);
#endif
  Serial.println();
}

void ready() {
#if LASER_PWM_ENABLED
  Serial.print(F("READY PANTILT/5 "));
#else
  Serial.print(F("READY PANTILT/4 "));
#endif
  Serial.print(CAL_ID);
  Serial.print(' '); Serial.print(lowerLimit(0), 1);
  Serial.print(' '); Serial.print(upperLimit(0), 1);
  Serial.print(' '); Serial.print(lowerLimit(1), 1);
  Serial.print(' '); Serial.println(upperLimit(1), 1);
}

bool parseNumber(const char *s, float &out) {
  if (!s || !*s) return false;
  // Decimal syntax only; reject NaN, Inf, hex and partial strings.
  const char *p = s;
  if (*p == '+' || *p == '-') ++p;
  bool digit = false, dot = false;
  for (; *p; ++p) {
    if (*p >= '0' && *p <= '9') digit = true;
    else if (*p == '.' && !dot) dot = true;
    else return false;
  }
  if (!digit) return false;
  char *end;
  double value = strtod(s, &end);
  if (*end || !isfinite(value) || value < -10000.0 || value > 10000.0) return false;
  out = (float)value;
  return true;
}

void acknowledge(const char *cmd) {
  updateLaser();
  lastContact = millis();
  Serial.print(F("OK ")); Serial.println(cmd);
  emitStatus();
}

void handleCommand(char *line) {
  char *tokens[5];
  byte count = 0;
  char *token = strtok(line, " \t");
  while (token) {
    if (count == 5) { Serial.println(F("ERR ARGUMENTS")); return; }
    tokens[count++] = token;
    token = strtok(NULL, " \t");
  }
  if (!count) return;
  const char *cmd = tokens[0];
  if (!strcmp(cmd, "HELLO") && count == 1) {
    // A new connection never resumes an old trajectory.
    stopMotion();
    laserRequested = false;
    laserInhibited = false;
    beamMode = 0;
    if (enabled) { paused = true; pauseReason = "RECONNECT"; }
    handshake = true;
    lastContact = millis();
    updateLaser();
    ready(); emitStatus(); return;
  }
  if (!strcmp(cmd, "STOP") && count == 1) {
    stopMotion(); laserRequested = false; beamMode = 0; acknowledge(cmd); return;
  }
  if (!strcmp(cmd, "DISABLE") && count == 1) {
    disableOutputs(); acknowledge(cmd); return;
  }
  if (!strcmp(cmd, "LASER") && count == 3) {
    if ((strcmp(tokens[1], "0") && strcmp(tokens[1], "1")) ||
        (strcmp(tokens[2], "0") && strcmp(tokens[2], "1"))) {
      Serial.println(F("ERR ARGUMENTS")); return;
    }
    bool requested = !strcmp(tokens[1], "1");
    if (requested && (!handshake || !enabled || paused)) {
      Serial.println(F("ERR ENABLE_REQUIRED")); return;
    }
    laserRequested = requested;
    blankOnSlew = !strcmp(tokens[2], "1");
    acknowledge(cmd); return;
  }
  if (!handshake) { Serial.println(F("ERR HELLO_REQUIRED")); return; }
#if LASER_PWM_ENABLED
  if (!strcmp(cmd, "DUTY") && count == 2) {
    char *end;
    long percent = strtol(tokens[1], &end, 10);
    if (*end || percent < 1 || percent > 100) {
      Serial.println(F("ERR ARGUMENTS")); return;
    }
    laserDuty = (byte)percent;
    if (laserOn) driveLaser(true);
    acknowledge(cmd); return;
  }
#endif
  if (!strcmp(cmd, "INHIBIT") && count == 2) {
    if (strcmp(tokens[1], "0") && strcmp(tokens[1], "1")) {
      Serial.println(F("ERR ARGUMENTS")); return;
    }
    laserInhibited = !strcmp(tokens[1], "1");
    acknowledge(cmd); return;
  }
  if (!strcmp(cmd, "BLANK") && count == 2) {
    if (strcmp(tokens[1], "0") && strcmp(tokens[1], "1")) {
      Serial.println(F("ERR ARGUMENTS")); return;
    }
    blankOnSlew = !strcmp(tokens[1], "1");
    acknowledge(cmd); return;
  }
  if (!strcmp(cmd, "PING") && count == 1) {
    lastContact = millis(); Serial.println(F("PONG")); return;
  }
  if (!strcmp(cmd, "STATUS") && count == 1) { acknowledge(cmd); return; }
  if (!strcmp(cmd, "RESUME") && count == 1) {
    if (!enabled || !paused) { Serial.println(F("ERR NOT_PAUSED")); return; }
    paused = false; pauseReason = "NONE";
    stopMotion(); laserRequested = false; beamMode = 0;
    lastTick = millis(); acknowledge(cmd); return;
  }
  if (!strcmp(cmd, "HOLD") && count == 1) {
    if (!enabled || paused) { Serial.println(F("ERR ENABLE_REQUIRED")); return; }
    stopMotion(); beamMode = 2; acknowledge(cmd); return;
  }
  if (!strcmp(cmd, "ARM") && count == 3) {
    float pan, tilt;
    if (!parseNumber(tokens[1], pan) || !parseNumber(tokens[2], tilt)) {
      Serial.println(F("ERR NUMBER")); return;
    }
    if (!inRange(0, pan) || !inRange(1, tilt)) { Serial.println(F("ERR LIMIT")); return; }
    if (enabled) { Serial.println(F("ERR ALREADY_ENABLED")); return; }
    currentAngle[0] = pan; currentAngle[1] = tilt; stopMotion();
    // Set each channel's pulse bounds before writing, and allow the timer to
    // emit the first pulse only after both starting positions are ready.
    int pulses[2] = {calibratedPulse(0, pan), calibratedPulse(1, tilt)};
    noInterrupts();
    for (byte a = 0; a < 2; ++a) {
      servos[a].attach(PINS[a], MIN_PULSE_US[a], MAX_PULSE_US[a]);
      servos[a].writeMicroseconds(pulses[a]);
    }
    interrupts();
    enabled = true; paused = false; pauseReason = "NONE";
    laserRequested = false; beamMode = 0;
    lastTick = millis(); acknowledge(cmd); return;
  }
  if (!strcmp(cmd, "MOVE") && (count == 4 || count == 5)) {
    float pan, tilt, speed;
    if (!parseNumber(tokens[1], pan) || !parseNumber(tokens[2], tilt) || !parseNumber(tokens[3], speed)) {
      Serial.println(F("ERR NUMBER")); return;
    }
    if (!inRange(0, pan) || !inRange(1, tilt) || speed < MIN_SPEED_DPS || speed > MAX_SPEED_DPS) {
      Serial.println(F("ERR LIMIT")); return;
    }
    if (!enabled || paused) { Serial.println(F("ERR ENABLE_REQUIRED")); return; }
    if (count == 5 && strcmp(tokens[4], "0") && strcmp(tokens[4], "1") && strcmp(tokens[4], "2")) {
      Serial.println(F("ERR ARGUMENTS")); return;
    }
    targetAngle[0] = pan; targetAngle[1] = tilt; speedDps = speed;
    beamMode = count == 5 ? (byte)(tokens[4][0]-'0') : 0;
    for (byte a = 0; a < 2; ++a) {
      if (targetAngle[a] == currentAngle[a]) velocityDps[a] = 0;
    }
    acknowledge(cmd); return;
  }
  Serial.println(F("ERR COMMAND_OR_ARGUMENTS"));
}

void checkTimeout() {
  if (enabled && !paused && (uint32_t)(millis() - lastContact) >= LINK_TIMEOUT_MS) {
    stopMotion(); paused = true; pauseReason = "TIMEOUT";
    laserRequested = false; beamMode = 0;
    emitStatus();
  }
}

void updateMotion() {
  uint32_t now = millis();
  if ((uint32_t)(now - lastTick) < TICK_MS) return;
  lastTick = now; // no catch-up jump after a delayed loop
  if (!enabled || paused) return;
  const float dt = TICK_MS / 1000.0f;
  const float dv = ACCELERATION_DPS2 * dt;
  for (byte a = 0; a < 2; ++a) {
    float difference = targetAngle[a] - currentAngle[a];
    if (difference == 0 || (fabs(difference) <= 0.0001f && fabs(velocityDps[a]) <= dv)) {
      currentAngle[a] = targetAngle[a]; velocityDps[a] = 0;
    } else {
      // Reserve the next step as well as braking distance. A plain sqrt(2ad)
      // starts braking too late with discrete20ms updates.
      float brakingSpeed = sqrt(dv*dv + 2.0f*ACCELERATION_DPS2*fabs(difference)) - dv;
      float desired = fmin(speedDps, brakingSpeed);
      if (difference < 0) desired = -desired;
      float change = desired - velocityDps[a];
      velocityDps[a] += fmax(-dv, fmin(dv, change));
      float step = velocityDps[a] * dt;
      // A newly shortened target can be inside the existing braking distance.
      // Preserve endpoint/servo limits even in that abrupt retargeting case.
      if ((difference > 0 && step >= difference) || (difference < 0 && step <= difference)) {
        currentAngle[a] = targetAngle[a]; velocityDps[a] = 0;
      } else {
        currentAngle[a] += step;
        if (currentAngle[a] <= lowerLimit(a)) { currentAngle[a] = lowerLimit(a); velocityDps[a] = 0; }
        if (currentAngle[a] >= upperLimit(a)) { currentAngle[a] = upperLimit(a); velocityDps[a] = 0; }
      }
    }
    servos[a].writeMicroseconds(calibratedPulse(a, currentAngle[a]));
  }
}

void setup() {
  driveLaser(false);
#if LASER_PWM_ENABLED
  pinMode(LASER_PIN, OUTPUT);
  TCCR2B = 0;
  TCCR2A = 0;
  TCNT2 = 0;
  OCR2A = LASER_PWM_TICKS - 1;
  OCR2B = (LASER_PWM_TICKS * laserDuty + 50) / 100 - 1;
  // Mode 7, fast PWM with OCR2A as TOP and a 1024 prescaler. At 16 MHz
  // this gives 100.16 Hz. Timer1 remains available to the Servo library.
  TCCR2A = _BV(WGM21) | _BV(WGM20);
  TCCR2B = _BV(WGM22) | _BV(CS22) | _BV(CS21) | _BV(CS20);
#endif
  for (byte a = 0; a < 2; ++a) { pinMode(PINS[a], OUTPUT); digitalWrite(PINS[a], LOW); }
  Serial.begin(115200);
#if LASER_PWM_ENABLED
  Serial.println(F("BOOT PANTILT/5"));
#else
  Serial.println(F("BOOT PANTILT/4"));
#endif
}

void loop() {
  // Check BEFORE accepting a late heartbeat: a timed-out link must latch.
  checkTimeout();
  for (byte i = 0; i < 32 && Serial.available(); ++i) {
    char c = (char)Serial.read();
    if (c == '!') {
      disableOutputs(); inputUsed = 0; discardLine = true;
      Serial.println(F("OK DISABLE")); emitStatus();
    } else if (c == '\n' || c == '\r') {
      if (discardLine) { Serial.println(F("ERR LINE_DISCARDED")); }
      else if (inputUsed) { inputLine[inputUsed] = '\0'; handleCommand(inputLine); }
      inputUsed = 0; discardLine = false;
    } else if (!discardLine) {
      if ((c >= 32 && c <= 126) || c == '\t') {
        if (inputUsed < sizeof(inputLine)-1) inputLine[inputUsed++] = c;
        else { inputUsed = 0; discardLine = true; }
      } else { inputUsed = 0; discardLine = true; }
    }
  }
  checkTimeout();
  updateMotion();
  updateLaser();
  uint32_t now = millis();
  if (handshake && (uint32_t)(now - lastReport) >= REPORT_MS) {
    lastReport = now; emitStatus();
  }
}
