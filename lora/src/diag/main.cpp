// Shows what the screen and power chips on a T-Board say about themselves.
#include <Arduino.h>
#include <Wire.h>
void scan(int a, int b, const char *t) {
  Wire.begin(a, b, 100000); Wire.setTimeOut(20);
  Serial.printf("%s %d/%d:", t, a, b);
  for (int i = 8; i < 120; i++) { Wire.beginTransmission(i); if (!Wire.endTransmission()) Serial.printf(" %02x", i); }
  Serial.println(); Wire.end();
}
int reg(int dev, int r) {
  Wire.beginTransmission(dev); Wire.write(r); Wire.endTransmission(false);
  return Wire.requestFrom(dev, 1) ? Wire.read() : -1;
}
void setup() { Serial.begin(115200); }
void loop() {
  Wire.begin(21, 22, 100000);
  Serial.printf("screen status %02x  power id %02x out %02x dc1 %02x ldo %02x  vbus/batt %02x %02x psram %d\n",
                reg(0x3C, 0), reg(0x34, 3), reg(0x34, 0x12), reg(0x34, 0x26), reg(0x34, 0x28), reg(0x34, 0), reg(0x34, 1), psramFound());
  Wire.end(); delay(1000);
}
