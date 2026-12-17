// Execute real firmware logic against a host line protocol, for integration tests.
#include <iostream>
#include "Servo.h"
uint32_t testMillis=0;
SerialShim Serial;
#include "../arduino/StarPointer/StarPointer.ino"
int main() {
  setup(); Serial.output.str("");
  std::string line;
  while(std::getline(std::cin,line)) {
    if(line.rfind("@TICK ",0)==0) {
      // The board runs independently of Python polling. Advance through the
      // interval so motion continues until the watchdog actually expires.
      uint32_t remaining=(uint32_t)std::stoul(line.substr(6));
      while(remaining--) { ++testMillis; loop(); }
    }
    else {
      for(char c:line+"\n")Serial.input.push_back(c);
      while(Serial.available())loop();
    }
    std::cout<<Serial.output.str()<<"@END\n"<<std::flush;
    Serial.output.str("");Serial.output.clear();
  }
}
