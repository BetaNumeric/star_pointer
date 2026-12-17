#include <cassert>
#include <cmath>
#include <iostream>
#include "Servo.h"
uint32_t testMillis=0;
SerialShim Serial;
#include "../arduino/StarPointer/StarPointer.ino"
void send(const std::string &text) {
  for(char c:text + "\n") Serial.input.push_back(c);
  while(Serial.available()) loop();
}
void step(uint32_t ms=20) { testMillis+=ms; loop(); }
bool near(float a,float b) {return std::fabs(a-b)<0.001;}
void assertLaser(bool on) {
  assert(laserOn==on);
#if LASER_PWM_ENABLED
  assert(pinModes[LASER_PIN]==OUTPUT);
  if (on && laserDuty<100) {
    assert(TCCR2A & _BV(COM2B1));
    assert(pinLevels[LASER_PIN]==LOW);  // the latch the pin falls back to when disconnected
    assert(OCR2B==(156UL*laserDuty+50)/100-1);
  } else {
    assert(!(TCCR2A & _BV(COM2B1)));
    assert(pinLevels[LASER_PIN]==(on ? HIGH : LOW));
  }
#else
  if (STAR_POINTER_LASER_MOSFET) {
    assert(pinLevels[LASER_PIN]==(on ? HIGH : LOW));
    assert(pinModes[LASER_PIN]==OUTPUT);
  } else {
    assert(pinLevels[LASER_PIN]==LOW);
    assert(pinModes[LASER_PIN]==(on ? OUTPUT : INPUT));
    assert(highWrites[LASER_PIN]==0);
  }
#endif
}
int main() {
  setup(); assert(!enabled && !servos[0].attached() && !servos[1].attached());
  assertLaser(false); assert(!laserRequested && blankOnSlew && highWrites[LASER_PIN]==0);
#if LASER_PWM_ENABLED
  assert(LASER_PIN==3 && OCR2A==155 && laserDuty==20);
  assert(TCCR2A==(_BV(WGM21)|_BV(WGM20)));
  assert(TCCR2B==(_BV(WGM22)|_BV(CS22)|_BV(CS21)|_BV(CS20)));
  send("DUTY 70"); assert(laserDuty==20); assertLaser(false);
#endif
  send("LASER 1 1"); assertLaser(false);
  send("ARM 0 0"); assert(!enabled);
  for(byte a=0;a<2;++a) for(byte i=0;i<POINT_COUNT[a];++i) {
    const CalibrationPoint &point=CALIBRATION[a][i];
    assert(calibratedPulse(a,point.degrees)==point.pulseUs);
  }
  assert(calibratedPulse(0,-30)==1278);
  assert(calibratedPulse(0,0)==1500 && calibratedPulse(1,0)==1470);
  assert(near(lowerLimit(0),-134) && near(upperLimit(0),134));
  assert(near(lowerLimit(1),-85) && near(upperLimit(1),82));
  float value;
  for(const char *bad:{"nan","inf","-inf","2.3junk","1e3","0x10",".","+","9999999999999999999999999999"})
    assert(!parseNumber(bad,value));
  assert(parseNumber("-0.25",value) && near(value,-0.25));
  send("HELLO");send("ARM -135 0"); assert(!enabled); // outer point rejected by margin
  send("ARM 0 0 extra"); assert(!enabled);
  send("ARM 0 0"); assert(enabled && !paused);
  assert(servos[0].pulse==1500 && servos[1].pulse==1470);
  send("MOVE 30 -45 8"); step();assert(near(currentAngle[0],0.16) && near(currentAngle[1],-0.16));
  send("MOVE 135 0 8");assert(near(targetAngle[0],30) && near(targetAngle[1],-45));
  send("MOVE 0 nan 8");assert(near(targetAngle[0],30));
  send("MOVE 0 0 0");assert(near(targetAngle[0],30));
  send("MOVE 0 0 121");assert(near(targetAngle[0],30));
  send("MOVE 0 0 8 extra");assert(near(targetAngle[0],30));
  send("STOP");float stopped=currentAngle[0];step();assert(near(currentAngle[0],stopped) && enabled);
  assert(near(velocityDps[0],0) && near(velocityDps[1],0));
  send("MOVE 40 40 8");
  for(int i=0;i<40;++i){step();if(i%10==0)send("PING");}
  assert(!paused && currentAngle[0]>stopped);
  float beforeTimeout=currentAngle[0];step(1200);assert(paused && enabled && near(currentAngle[0],beforeTimeout));
  send("PING");send("MOVE 0 0 8");step();assert(paused && near(currentAngle[0],beforeTimeout));
  send("RESUME");assert(!paused && !moving());
  send("MOVE 0 0 30");
  for(int i=0;i<100;++i){step();if(i%10==0)send("PING");}
  assert(near(currentAngle[0],0) && near(currentAngle[1],0));
  send("MOVE 30 30 8");step();
  send("HELLO");assert(paused && !strcmp(pauseReason,"RECONNECT"));
  send("RESUME"); assert(!moving());
  send("MOVE 20 20 8");step(1200);send("PING");assert(paused); // late heartbeat cannot resume
  send("DISABLE");assert(!enabled && !servos[0].attached());
  send("ARM 134 -85");assert(enabled && servos[0].pulse==2493 && servos[1].pulse==562);
  send("DISABLE");send("ARM -134 82");assert(enabled && servos[0].pulse==507 && servos[1].pulse==2377);
  send(std::string(110,'9')+"\nMOVE 999 0 8");assert(near(targetAngle[0],-134));
  send("MOVE 0 ! 0 8");assert(!enabled && !servos[1].attached());
  send("ARM 0 0");send("MOVE 10 10 8");
  testMillis=UINT32_MAX-100;lastContact=testMillis;lastTick=testMillis;lastReport=testMillis;
  step(200); assert(!paused && currentAngle[0]<=0.161); // wrap and no catch-up jump
  step(1100);assert(paused);
  // Accelerated high-speed motion reaches and brakes at a fixed target.
  send("DISABLE");send("ARM 0 0");send("MOVE 80 -80 120");
  step();assert(near(velocityDps[0],12) && near(currentAngle[0],0.24));
  bool braked=false;
  for(int i=0;i<100 && moving();++i) {
    float previousVelocity=velocityDps[0];
    step();if(i%10==0)send("PING");
    assert(fabs(velocityDps[0]-previousVelocity)<=12.001f);
    assert(currentAngle[0]<=80 && currentAngle[0]>=0);
    assert(currentAngle[1]>=-80 && currentAngle[1]<=0);
    if(velocityDps[0]<previousVelocity)braked=true;
  }
  assert(braked && !moving() && near(currentAngle[0],80) && near(currentAngle[1],-80));
  // Repeated MOVE does not restart acceleration; reversal brakes first.
  send("DISABLE");send("ARM 0 0");send("MOVE 80 0 120");
  for(int i=0;i<10;++i)step();
  assert(near(velocityDps[0],120));
  send("MOVE 75 0 120");step();assert(near(velocityDps[0],120));
  float beforeReverse=currentAngle[0];
  send("MOVE -80 0 120");step();
  assert(near(velocityDps[0],108) && currentAngle[0]>beforeReverse);
  send("STOP");assert(near(velocityDps[0],0) && !moving());
  float frozen=currentAngle[0];step();assert(near(currentAngle[0],frozen));
  send("MOVE 80 0 120");step();step(1200);
  assert(paused && near(velocityDps[0],0));
  // Check the laser output for the selected wiring throughout tracking and faults.
  send("DISABLE");send("HELLO");
#if LASER_PWM_ENABLED
  send("DUTY 35"); assert(laserDuty==35 && !laserRequested); assertLaser(false);
  for (const char *command : {"DUTY 0", "DUTY 101", "DUTY 32.5", "DUTY 15 extra"}) {
    send(command); assert(laserDuty==35); assertLaser(false);
  }
#endif
  send("ARM 0 0");send("LASER 1 1");assertLaser(true);
#if LASER_PWM_ENABLED
  send("DUTY 100"); assert(laserDuty==100); assertLaser(true);
  send("DUTY 25"); assert(laserDuty==25); assertLaser(true);
#endif
  send("MOVE 60 20 60 0");assert(moving());assertLaser(false);assert(laserRequested);
  for(int i=0;i<100 && moving();++i) {step();if(i%10==0)send("PING");}
  assert(!moving());assertLaser(true);
  send("MOVE -60 -20 60 1");assert(moving());assertLaser(true);
  send("MOVE 20 20 60 2");assertLaser(false);
  for(int i=0;i<120 && moving();++i) {step();if(i%10==0)send("PING");}
  assert(!moving() && laserRequested);assertLaser(false); // gap wait stays dark at HOLD
  send("LASER 1 0");assertLaser(true);
  send("MOVE -20 -20 60 0");assert(moving());assertLaser(true); // blanking unchecked
  send("HOLD");assert(!moving() && laserRequested);assertLaser(true);
  send("LASER 1 1");assertLaser(false);
  send("MOVE 0 0 60 1");assertLaser(true);
  send("LASER true 1");assertLaser(true);
  send("LASER 0 1 extra");assertLaser(true);
  send("MOVE 40 0 60 3");assert(near(targetAngle[0],0));assertLaser(true);
  send("STOP");assert(!laserRequested);assertLaser(false);
  send("BLANK 0");assert(!blankOnSlew && !laserRequested);assertLaser(false);
  send("BLANK 1");assert(blankOnSlew && !laserRequested);assertLaser(false);
  send("MOVE 10 10 60 1");send("PING");assertLaser(false);
  send("LASER 1 1");assertLaser(true);
  step(1200);assert(paused && !laserRequested);assertLaser(false);
  send("PING");send("RESUME");assertLaser(false);
  send("LASER 1 1");assertLaser(true);
  send("HELLO");assert(paused && !laserRequested);assertLaser(false);
  send("RESUME");assertLaser(false);
  send("LASER 1 1");assertLaser(true);
  send("DISABLE");assert(!laserRequested);assertLaser(false);
  send("ARM 0 0");assertLaser(false);
  // The independent inhibit survives every beam policy/movement command.
  send("INHIBIT 1");assert(laserInhibited);send("LASER 1 0");assert(laserRequested);assertLaser(false);
#if LASER_PWM_ENABLED
  send("DUTY 40");assert(laserDuty==40 && laserRequested);assertLaser(false);
#endif
  send("MOVE 20 20 60 1");step();assert(moving());assertLaser(false);
  send("BLANK 0");assertLaser(false);
  send("INHIBIT 2");assert(laserInhibited);assertLaser(false);
  send("INHIBIT 0");assert(!laserInhibited && laserRequested);assertLaser(true);
  send("INHIBIT 1");send("STOP");send("INHIBIT 0");assert(!laserRequested);assertLaser(false);
  send("LASER 1 1");send("!");assert(!enabled && !laserRequested);assertLaser(false);
  std::cout<<"PASS: calibration, motion, bounds, timeout/reconnect, D"<<(int)LASER_PIN<<" "
           <<(LASER_PWM_ENABLED ? "100 Hz PWM" : STAR_POINTER_LASER_MOSFET ? "on/off MOSFET" : "direct sink")
           <<", tracking/slew/gap blanking and off latches.\n";
}
