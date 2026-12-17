#pragma once
#define WIFI_OFF 0
struct WiFiMock{
 bool persist=true, sleep=false;
 int selectedMode=-1;
 void persistent(bool p){persist=p;}
 void mode(int m){selectedMode=m;}
 void forceSleepBegin(){sleep=true;}
};
extern WiFiMock WiFi;
