// Shared by the hub and every node: radio settings, screen and board pins
// (Heltec WiFi LoRa 32 V3, or a TTGO/LilyGO T-Beam v1.1 or LoRa32 with the older SX1276 radio when built with -DTBOARD).
#pragma once
#include <Arduino.h>
#include <RadioLib.h>
#include <Adafruit_SSD1306.h>
#include <Wire.h>

// US 902-928 MHz. 500 kHz bandwidth, so a fixed channel fits the FCC digital-modulation rules.
constexpr float FREQ = 915.0, BW = 500.0;
constexpr int SF = 9, CR = 5, POWER = 17, PREAMBLE = 12, SYNC = 0x5D;
constexpr size_t MAX_PKT = 200;

#ifdef TBOARD
SX1276 radio = new Module(18, 26, RADIOLIB_NC, RADIOLIB_NC);
#else
SX1262 radio = new Module(8, 14, 12, 13);
#endif
Adafruit_SSD1306 oled(128, 64, &Wire, -1, 400000, 400000);
volatile bool dio1 = false;
IRAM_ATTR void onDio1() { dio1 = true; }

#ifdef LINK_DEBUG
#define STEP(x) do { Serial.println(x); Serial.flush(); } while (0)
#else
#define STEP(x)
#endif

bool haveScreen = false;

// The screen turns off after a while to spare it. The board's button (PRG on a Heltec, the middle one on a T-Beam) wakes it.
constexpr uint32_t SCREEN_MS = 120000;
#ifdef TBOARD
constexpr int BUTTON = 38;   // has its own pull-up on the board
#else
constexpr int BUTTON = 0;
#endif
volatile bool pressed = false;
IRAM_ATTR void onButton() { pressed = true; }

#ifdef TBOARD
// T-Beams have a power chip (AXP192) that feeds the radio and screen. Turn those on at 3.3 V, and the GPS off.
inline void tbeamPower() {
  auto put = [](uint8_t r, uint8_t v) { Wire.beginTransmission(0x34); Wire.write(r); Wire.write(v); return Wire.endTransmission(); };
  Wire.beginTransmission(0x34); Wire.write(0x12);
  if (Wire.endTransmission(false) || !Wire.requestFrom(0x34, 1)) return;  // no such chip: a plain LoRa32
  uint8_t on = Wire.read();
  put(0x26, 0x68); put(0x28, 0xFF); put(0x12, (on | 0x07) & ~0x08);
  delay(50);
}
#endif

// The screen is optional: if it doesn't answer, the board carries on without it.
inline void screenBegin() {
#ifdef TBOARD
  // Screen wiring differs between versions: 21/22 on newer boards, 4/15 on the first one. Use whichever answers.
  pinMode(16, OUTPUT); digitalWrite(16, LOW); delay(50); digitalWrite(16, HIGH); delay(100);
  Wire.begin(21, 22, 400000);
  tbeamPower();
  Wire.beginTransmission(0x3C);
  if (Wire.endTransmission()) { Wire.end(); Wire.begin(4, 15, 400000); }
#else
  pinMode(36, OUTPUT); digitalWrite(36, LOW);  // screen power
  pinMode(21, OUTPUT); digitalWrite(21, LOW); delay(50); digitalWrite(21, HIGH); delay(100);
  Wire.begin(17, 18, 400000);
#endif
  Wire.setTimeOut(20);
  for (int i = 0; i < 5 && !haveScreen; i++) {
    Wire.beginTransmission(0x3C);
    int e = Wire.endTransmission();
    STEP("screen " + String(e));
    haveScreen = e == 0;
    if (!haveScreen) delay(100);
  }
  if (!haveScreen) return;
  haveScreen = oled.begin(SSD1306_SWITCHCAPVCC, 0x3C, false, false);
  // On all day, so keep it gentle. The T-Beam's screen can't be read at the lowest setting.
#ifdef TBOARD
  oled.ssd1306_command(SSD1306_SETCONTRAST); oled.ssd1306_command(0x50);
#else
  oled.dim(true);
#endif
  oled.setTextColor(SSD1306_WHITE); oled.setTextWrap(false);
  pinMode(BUTTON, BUTTON == 0 ? INPUT_PULLUP : INPUT);
  attachInterrupt(digitalPinToInterrupt(BUTTON), onButton, FALLING);
  STEP("screen ready " + String(haveScreen));
}

// Call from loop(). Switches the screen on or off when it's time; returns whether it's worth drawing.
inline bool screenAwake() {
  static bool on = true; static uint32_t since = 0, told = 0;
  if (!haveScreen) return false;
  if (pressed) {
    pressed = false; since = millis();
    if (!on) { on = true; oled.ssd1306_command(SSD1306_DISPLAYON); }
  } else if (on ? millis() - since > SCREEN_MS : millis() - told > 60000) {   // repeated each minute in case the screen missed it
    on = false; told = millis(); oled.ssd1306_command(SSD1306_DISPLAYOFF);
  }
  return on;
}

inline int linkBegin() {
#ifdef TBOARD
  for (int p : {23, 14, 12}) { pinMode(p, OUTPUT); digitalWrite(p, LOW); delay(5); digitalWrite(p, HIGH); delay(10); }  // radio reset, by version
  SPI.begin(5, 19, 27, 18);
  int e = radio.begin(FREQ, BW, SF, CR, SYNC, POWER, PREAMBLE);
  if (e) return e;
  radio.setCRC(true);
#else
  SPI.begin(9, 11, 10, 8);
  int e = radio.begin(FREQ, BW, SF, CR, SYNC, POWER, PREAMBLE, 1.8);
  STEP("radio " + String(e));
  if (e) return e;
  radio.setDio2AsRfSwitch(true);
  radio.setCRC(2);
#endif
  radio.setPacketReceivedAction(onDio1);
  return radio.startReceive();
}

inline void show(const String &a, const String &b = "", const String &c = "", const String &d = "") {
  if (!haveScreen) return;
  oled.clearDisplay();
  const String *rows[] = {&a, &b, &c, &d};
  for (int i = 0; i < 4; i++) { oled.setCursor(0, 2 + i * 16); oled.print(*rows[i]); }
  oled.display();
}

inline bool channelBusy() {
#ifdef TBOARD
  // RadioLib needs a second radio pin for this, and that pin varies between versions, so read the chip's own flag.
  if (radio.startChannelScan()) return false;
  for (uint32_t t = millis(); !digitalRead(26) && millis() - t < 50;) yield();
  return radio.getIRQFlags() & RADIOLIB_SX127X_CLEAR_IRQ_FLAG_CAD_DETECTED ? true : false;
#else
  return radio.scanChannel() == RADIOLIB_LORA_DETECTED;
#endif
}

// Listens first so boards don't talk over each other, then sends and goes back to receiving.
inline int linkSend(uint8_t *buf, size_t n, int tries = 6) {
  for (int i = 0; i < tries && channelBusy(); i++) delay(random(20, 120));
  int e = radio.transmit(buf, n);
  dio1 = false;
  radio.startReceive();
  return e;
}

// Returns the packet length, or 0 if nothing valid arrived.
inline size_t linkReceive(uint8_t *buf, float &rssi, float &snr) {
  if (!dio1) return 0;
  dio1 = false;
  size_t n = radio.getPacketLength();
  int e = (n && n <= MAX_PKT) ? radio.readData(buf, n) : -1;
  rssi = radio.getRSSI(); snr = radio.getSNR();
  radio.startReceive();
  return e == RADIOLIB_ERR_NONE ? n : 0;
}
