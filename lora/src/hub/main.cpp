// Hub receiver: a plain radio for the Pi. It holds no keys, so it can't read or forge anything.
// To Pi:   READY.. | RX <rssi> <snr> <hex> | SENT | ERR <text> | ALIVE <rx> <tx>
// From Pi: TX <hex> | NOTE <text for the screen> | PING
#include "link.h"
uint32_t rx = 0, tx = 0, lastAlive = 0, lastRx = 0, lastPi = 0, lastDraw = 0;
float rssi = 0, snr = 0;
String line, note;
uint8_t buf[256];

void setup() {
  Serial.setRxBufferSize(1024);
  Serial.begin(115200);
  screenBegin();
  int e;
  while ((e = linkBegin())) { show("Power hub", "Radio error " + String(e)); Serial.printf("ERR radio %d\n", e); delay(5000); }
  Serial.printf("READY hub 1 %.1f BW%.0f SF%d\n", FREQ, BW, SF);
}

void command(const String &s) {
  lastPi = millis();
  if (s == "PING") Serial.println("PONG");
  else if (s.startsWith("NOTE ")) note = s.substring(5, 26);
  else if (s.startsWith("TX ")) {
    size_t n = (s.length() - 3) / 2;
    if (!n || n > MAX_PKT || (s.length() - 3) % 2) { Serial.println("ERR length"); return; }
    for (size_t i = 0; i < n; i++) {
      char h[3] = {s[3 + 2 * i], s[4 + 2 * i], 0}, *end;
      buf[i] = strtoul(h, &end, 16);
      if (*end) { Serial.println("ERR hex"); return; }
    }
    int e = linkSend(buf, n);
    if (e) Serial.printf("ERR send %d\n", e); else { tx++; Serial.println("SENT"); }
  } else Serial.println("ERR command");
}

void loop() {
  if (size_t n = linkReceive(buf, rssi, snr)) {
    rx++; lastRx = millis();
    Serial.printf("RX %.0f %.1f ", rssi, snr);
    for (size_t i = 0; i < n; i++) Serial.printf("%02x", buf[i]);
    Serial.println();
  }
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') { line.trim(); if (line.length()) command(line); line = ""; }
    else if (line.length() < 450) line += c;
  }
  if (millis() - lastAlive > 10000) { lastAlive = millis(); Serial.printf("ALIVE %u %u\n", rx, tx); }
  if (screenAwake() && millis() - lastDraw > 1000) {
    lastDraw = millis();
    bool pi = lastPi && millis() - lastPi < 30000;
    show(pi ? "POWER HUB   Pi OK" : "POWER HUB   no Pi", "rx " + String(rx) + "  tx " + String(tx),
         rx ? String((millis() - lastRx) / 1000) + "s ago " + String(rssi, 0) + "dBm" : "Waiting for nodes", note);
  }
}
