
#include <Servo.h>

Servo myServo;

// D5 on WeMos D1 = ESP8266 GPIO14
const int SERVO_PIN = 14;

void moveServo(int angle) {
  // MS62 supports approximately 0 to 270 degrees
  angle = constrain(angle, 0, 270);

  // Convert angle into servo pulse width
  int pulse = map(angle, 0, 270, 500, 2500);

  myServo.writeMicroseconds(pulse);

  Serial.printf("Angle: %d, Pulse: %d us\n",
                angle, pulse);
}

void setup() {
  Serial.begin(115200);

  // MS62 full control pulse range
  myServo.attach(SERVO_PIN, 500, 2500);

  // Start at the center (135 degrees)
  moveServo(135);
  delay(1500);
}

void loop() {
  moveServo(0);
  delay(2000);

  moveServo(135);
  delay(2000);

  moveServo(270);
  delay(2000);

  moveServo(135);
  delay(2000);
}