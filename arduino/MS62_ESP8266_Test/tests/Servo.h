#pragma once
class Servo{
 bool enabled=false;
 public:
 int pulse=-1, firstPulse=-1, pin=-1, minimum=-1, maximum=-1;
 unsigned char attach(int p,unsigned short lo,unsigned short hi,int start){
   enabled=true;pin=p;minimum=lo;maximum=hi;firstPulse=pulse=start;return p;
 }
 void detach(){enabled=false;}
 bool attached(){return enabled;}
 void writeMicroseconds(int p){pulse=p;}
};
