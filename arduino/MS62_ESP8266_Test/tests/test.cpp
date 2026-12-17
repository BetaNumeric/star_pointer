#include <cassert>
#include <iostream>
#include "Arduino.h"
#include "ESP8266WiFi.h"
uint32_t testClock=0;
int yields=0;
SerialMock Serial;
WiFiMock WiFi;
#include "../MS62_ESP8266_Test.ino"
void send(const std::string &text){
 for(char c:text+"\n")Serial.input.push_back(c);
 while(Serial.available())loop();
}
void finish(){for(int i=0;i<1100;++i){testClock+=20;loop();}}
int main(){
 setup();
 assert(!testServo.attached() && currentUs==1500 && lowUs==1000 && highUs==2000);
 assert(!WiFi.persist && WiFi.sleep && WiFi.selectedMode==WIFI_OFF);
 send("expand");assert(lowUs==900 && highUs==2100 && currentUs==1500 && !testServo.attached());
 send("expand extra");assert(lowUs==900 && highUs==2100);
 for(int i=0;i<10;++i) { send("expand"); }
 assert(lowUs==500 && highUs==2500 && currentUs==1500 && targetUs==1500);
 send("range 1000 2000");assert(lowUs==1000 && highUs==2000);
 int parsed;int16_t angle;
 for(const char *bad:{"-1","nan","1500junk","999999999999999999999","","15.5"})assert(!parseInteger(bad,parsed));
 for(const char *bad:{"nan","inf","1e2","1.23",".1","361","-360.1","999999999999","+","1junk"})assert(!parseAngle(bad,angle));
 assert(parseAngle("-45.5",angle)&&angle==-455);
 assert(parseAngle("+360.0",angle)&&angle==3600);
 send("u 1400");assert(!testServo.attached() && currentUs==1400);
 send("on");assert(testServo.firstPulse==1400 && testServo.pin==14);
 send("u 1550");assert(targetUs==1550 && currentUs<1550);finish();assert(currentUs==1550);
 send("mark 0");assert(markCount==1 && marks[0].pulseUs==1550);
 send("u 1600");send("mark 45");assert(markCount==1);finish();
 send("mark 45");assert(markCount==2);
 send("mark 0");assert(markCount==2&&marks[0].pulseUs==1600); // replace
 send("u 950");assert(targetUs==1600); // conservative initial limits
 send("range 900 2100");assert(lowUs==900 && currentUs==1600);
 send("u 950");finish();assert(currentUs==950);
 send("range 1000 2000");assert(lowUs==900); // cannot exclude current pulse
 send("range 499 2500");assert(lowUs==900);
 send("range 500 2501");assert(highUs==2100);
 send("range 1500 500");assert(lowUs==900);
 send("range 500 2500 extra");assert(lowUs==900);
 // Regression for the user's 2100 us test-window limit: expansion never moves,
 // but subsequently permits a higher pulse while preserving prior ramp state.
 send("center");finish();send("range 500 2100");send("u 2100");finish();
 assert(currentUs==2100 && targetUs==2100);
 send("u 2150");assert(targetUs==2100);
 send("expand");assert(highUs==2200 && lowUs==500 && currentUs==2100 && targetUs==2100);
 send("u 2150");finish();assert(currentUs==2150);
 send("range 500 2500");send("u 500");finish();assert(currentUs==500);
 send("u 2500");finish();assert(currentUs==2500 && testServo.pulse==2500);
 send("u 499");assert(targetUs==2500);
 send("u 2501");assert(targetUs==2500);
 send("center");testClock+=20;loop();send("stop");int stopped=currentUs;finish();assert(currentUs==stopped&&testServo.attached());
 send("center");finish();assert(currentUs==1500);
 send("step 1");send("+");finish();assert(currentUs==1501);
 send("-");finish();assert(currentUs==1500);
 send("step 0");assert(nudgeUs==1);send("step 101");assert(nudgeUs==1);
 send("u 1500junk");assert(targetUs==1500);
 send("u 1600 extra");assert(targetUs==1500);
 send("off");assert(!testServo.attached());send("mark 30");assert(markCount==2);
 send("on");assert(testServo.firstPulse==1500);
 send("u 2000");
 Serial.input.push_back('!');loop();assert(!testServo.attached() && targetUs==currentUs); // no newline needed
 send("\non");assert(testServo.attached());
 int before=targetUs;send(std::string(100,'9'));assert(targetUs==before);
 std::string invalid("u 1600");invalid.push_back('\0');invalid+=" u 1700";send(invalid);assert(targetUs==before);
 send("center");finish();send("clear");assert(markCount==0);
 for(int i=0;i<32;++i) { send("mark "+std::to_string(i)); }
 assert(markCount==32);
 send("mark 40");assert(markCount==32);send("mark 0");assert(markCount==32);
 Serial.output.str("");send("report");std::string report=Serial.output.str();
 assert(report.find("axis,measured_degrees,pulse_us")!=std::string::npos);
 assert(report.find("MS62/pan,0.0,1500")<report.find("MS62/pan,31.0,1500"));assert(yields>=32);
 send("clear");send("mark -10.5");send("mark 0");Serial.output.str("");send("report");
 assert(Serial.output.str().find("MS62/pan,-10.5,1500")!=std::string::npos);
 send("u 1700");testClock=UINT32_MAX-5;lastTick=testClock;testClock+=25;loop();assert(currentUs==1502);
 testClock+=2000;loop();assert(currentUs==1504); // no catch-up jump
 std::cout<<"PASS: startup, Wi-Fi disabled, attach pulse, range validation, ramping, parsing, marks, stop/off, millis wrap.\n";
}
