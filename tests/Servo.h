// Host-only Arduino/Servo shim for exercising the actual .ino logic.
#pragma once
#include <cstdint>
#include <deque>
#include <sstream>
#include <iomanip>
#include <string>
using byte = uint8_t;
#define F(x) x
#define OUTPUT 1
#define INPUT 0
#define LOW 0
#define HIGH 1
#define F_CPU 16000000UL
#define _BV(bit) (1U << (bit))
enum { WGM20=0, WGM21=1, WGM22=3, COM2B1=5, CS20=0, CS21=1, CS22=2 };
struct Timer2Shim { byte controlA=0, controlB=0, counter=0, compareA=0, compareB=0; };
inline Timer2Shim &timer2() { static Timer2Shim registers; return registers; }
#define TCCR2A (timer2().controlA)
#define TCCR2B (timer2().controlB)
#define TCNT2 (timer2().counter)
#define OCR2A (timer2().compareA)
#define OCR2B (timer2().compareB)
static int pinModes[32] = {};
static int pinLevels[32] = {};
static int highWrites[32] = {};
inline void pinMode(int pin,int mode) { pinModes[pin] = mode; }
inline void digitalWrite(int pin,int value) { pinLevels[pin] = value; if (value != LOW) ++highWrites[pin]; }
inline void noInterrupts() {}
inline void interrupts() {}
extern uint32_t testMillis;
inline uint32_t millis() { return testMillis; }
struct SerialShim {
  std::deque<char> input;
  std::ostringstream output;
  void begin(int) {}
  int available() { return (int)input.size(); }
  int read() { char c=input.front(); input.pop_front(); return c; }
  template<class T> void print(T v) { output << v; }
  void print(float v, int precision) { output << std::fixed << std::setprecision(precision) << v; }
  template<class T> void println(T v) { print(v); output << '\n'; }
  void println() { output << '\n'; }
  void println(float v, int precision) { print(v,precision); output << '\n'; }
};
extern SerialShim Serial;
class Servo {
  bool active=false;
  int minPulse=544, maxPulse=2400;
public:
  int pulse=1500;
  void writeMicroseconds(int value) { pulse=value<minPulse ? minPulse : value>maxPulse ? maxPulse : value; }
  int attach(int,int lo,int hi) { minPulse=lo; maxPulse=hi; active=true; return 1; }
  void detach() { active=false; }
  bool attached() { return active; }
};
