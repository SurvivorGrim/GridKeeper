// The only settings these boards may change on a Bluetti (Elite 100/200 V2): the working mode, the
// Customized charge range, the charging speed, the grid input current, the AC and DC outputs, ECO and the screen timeout.
// Plain C++ so it can be tested on a PC.
#pragma once
#include <stdint.h>
#include <stddef.h>
constexpr uint16_t MODE_REG = 2005;   // 1 Customized UPS, 2 PV Priority UPS, 3 Standard UPS, 4 Time Control UPS
constexpr uint16_t LOW_REG = 2022, HIGH_REG = 2023;   // the Customized range, in percent
constexpr uint16_t SPEED_REG = 2020;   // 0 Standard, 1 Silent, 2 Turbo
constexpr uint16_t AMPS_REG = 2214;   // most current from the grid, in amps: the Elite 200 V2's input limit, the Apex 300's charging limit
constexpr uint16_t AMPS2_REG = 2272;   // the input limit on the Elite 100 V2 and the Apex 300
// Numbers from bluetti-bt-lib, the same on the Elite 100 V2 and the Apex 300. Order: how the hub asks for them.
constexpr uint16_t SWITCH_REGS[5] = {2011, 2012, 2017, 2014, 2067};   // AC output, DC output, ECO for AC, ECO for DC, screen timeout
constexpr int SCREEN = 4;
inline bool switchOk(int which, int v) { return which >= 0 && which < SCREEN ? v == 0 || v == 1 : which == SCREEN && v >= 2 && v <= 5; }   // screen: 30 s, 1 min, 5 min, never
inline int switchOf(int reg) { for (int i = 0; i < 5; i++) if (SWITCH_REGS[i] == reg) return i; return -1; }
// ECO and screen in one small number, to keep the radio message short. -1 = not known.
inline int packExtras(int ecoAc, int ecoDc, int screen) { auto f = [](int v, int most) { return v >= 0 && v <= most ? v + 1 : 0; }; return f(ecoAc, 1) + 3 * f(ecoDc, 1) + 9 * f(screen, 8); }
inline bool ampsOk(int v) { return v >= 1 && v <= 12; }
inline bool rangeOk(int low, int high) { return low >= 10 && high <= 100 && high - low >= 5; }
// Nobody watches a unit on solar once the hub is silent this long, so its board puts it back on the grid.
constexpr uint32_t HUB_SILENT_MS = 600000;
inline bool leaveSolar(int mode, uint32_t silentMs) { return mode == 2 && silentMs > HUB_SILENT_MS; }
// The low limit that goes with the grid mode: nearly full, and always 5 below the high one. 0 = leave it, the high one isn't known. Same as own_low in lora_hub.py.
inline int gridLow(int high) { return high < 15 || high > 100 ? 0 : high - 5 > 95 ? 95 : high - 5; }
// Which settings the hub may ask to see (function 3, reading only). Left out: 2200-2206, probably the app's passcode, and 12000-12999, Wi-Fi details.
inline bool readOk(int from, int count) {
  int to = from + count - 1;
  return count >= 1 && count <= 40 && from >= 100 && to < 30000 && !(from <= 2206 && to >= 2200) && !(from <= 12999 && to >= 12000);
}
inline uint16_t modbusCrc(const uint8_t *p, size_t n) {
  uint16_t c = 0xFFFF;
  while (n--) { c ^= *p++; for (int i = 0; i < 8; i++) c = c & 1 ? c >> 1 ^ 0xA001 : c >> 1; }
  return c;
}
// Builds the write message. Refuses every other setting, and values outside these limits.
inline bool settingMessage(int reg, int v, uint8_t out[8]) {
  bool ok = reg == SPEED_REG ? v >= 0 && v <= 2 : reg == AMPS_REG || reg == AMPS2_REG ? ampsOk(v) : reg == MODE_REG ? v == 1 || v == 2 : reg == LOW_REG ? v >= 10 && v <= 95 : reg == HIGH_REG ? v >= 15 && v <= 100 : switchOk(switchOf(reg), v);
  if (!ok) return false;
  const uint8_t m[6] = {1, 6, (uint8_t)(reg >> 8), (uint8_t)reg, 0, (uint8_t)v};
  for (int i = 0; i < 6; i++) out[i] = m[i];
  uint16_t c = modbusCrc(m, 6); out[6] = c; out[7] = c >> 8;
  return true;
}
