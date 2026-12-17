#pragma once
#include <cstdint>
#include <deque>
#include <sstream>
#include <string>
using byte=uint8_t;
#define F(x) x
#define OUTPUT 1
#define LOW 0
extern uint32_t testClock;
extern int yields;
inline uint32_t millis(){return testClock;}
inline void delay(unsigned long ms){testClock+=(uint32_t)ms;}
inline void yield(){++yields;}
inline void pinMode(int,int){}
inline void digitalWrite(int,int){}
struct SerialMock{
 std::deque<char> input;
 std::ostringstream output;
 void begin(int){}
 int available(){return (int)input.size();}
 int read(){char c=input.front();input.pop_front();return c;}
 template<class T> void print(T x){output<<x;}
 template<class T> void println(T x){output<<x<<'\n';}
 void println(){output<<'\n';}
};
extern SerialMock Serial;
