// What the Smart Home Panel 2 reports, unpacked from its messages (protobuf), and the compact form sent to the hub.
// Plain C++ with no hardware in it, so it can be tested on a PC.
#pragma once
#include <stdint.h>
#include <string.h>
#include <initializer_list>

struct PanelData {
  uint32_t at = 0;             // when the last power reading came in; 0 = never
  float watts[12] = {}, gridW = 0, useW = 0;
  uint16_t leftMin = 0;        // battery time left, as the panel sees it
  int powerSta = -1;           // 0 grid, 1 battery, 2 generator, 3 emergency stop, 4 off
  int gridSta = -1, gridV = 0, soc = -1, reserve = 0;
  int mode = -1, eps = -1, chargeMax = 0, chargeW = 0;   // mode: 0 none (backup), 1 time of use, 2 self-powered, 3 scheduled; -1 not heard
  int8_t on[12] = {-1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1};  // 0 off, 1 on, 2 emergency stop, -1 not heard yet
  uint8_t link[12] = {}, amps[12] = {};
  uint8_t prio[12] = {}, midLow = 0;   // outage priority list: place in the list (1 = first), plus 128 when switched on there and 64 when it has a type; 0 = not heard
  bool prioOdd = false;        // the list came with something in it we don't know, so it must not be sent back
  int genW = -1, genMax = -1, genType = -1, genSet = -1;   // generator settings: battery charging power, most it can give
  char name[12][33] = {};
  // Each circuit's details exactly as the panel last sent them with its name, so a new name can go back with everything else unchanged.
  struct Info { uint8_t split[8] = {}, splitLen = 0; bool odd = false; uint16_t amps = 0, icon = 0, heard[4] = {}; } info[12];   // heard: how often each of fields 1 to 4 came in; 0 = never
  int mainA = -1;              // "master_cur" in the panel's settings
  struct Source { uint8_t flags = 0, soc = 0, ctrl = 0, force = 0; int outW = 0, inW = 0, pvLow = 0, pvHigh = 0; } src[3];
};

namespace panel {
struct Field { uint32_t num; uint8_t type; uint64_t val; const uint8_t *p; size_t n; };
struct Reader {
  const uint8_t *p, *end;
  bool varint(uint64_t &v) {
    v = 0;
    for (int s = 0; p < end && s < 64; s += 7) { uint8_t b = *p++; v |= (uint64_t)(b & 0x7F) << s; if (!(b & 0x80)) return true; }
    return false;
  }
  bool next(Field &f) {
    uint64_t k;
    if (p >= end || !varint(k)) return false;
    f.num = k >> 3; f.type = k & 7; f.p = p; f.n = 0; f.val = 0;
    if (f.type == 0) return varint(f.val);
    if (f.type == 2) { uint64_t n; if (!varint(n) || n > (uint64_t)(end - p)) return false; f.p = p; f.n = n; p += n; return true; }
    f.n = f.type == 5 ? 4 : f.type == 1 ? 8 : 0;
    if (!f.n || (size_t)(end - p) < f.n) return false;
    f.p = p; p += f.n; return true;
  }
};
inline float number(const Field &f) { float x = 0; if (f.type == 5) memcpy(&x, f.p, 4); return x; }
template <class F> void each(const uint8_t *p, size_t n, F fn) { Reader r{p, p + n}; Field f; while (r.next(f)) fn(f); }
inline void floats(const Field &f, float *out, int max, int &i) {   // packed or one by one
  if (f.type == 5) { if (i < max) out[i++] = number(f); }
  else if (f.type == 2) for (size_t k = 0; k + 4 <= f.n && i < max; k += 4) memcpy(&out[i++], f.p + k, 4);
}

// Power readings, about every 3 seconds.
inline void readTime(PanelData &d, const uint8_t *p, size_t n, uint32_t now) {
  each(p, n, [&](const Field &a) {
    if (a.type != 2) return;
    if (a.num == 2) { int i = 0; each(a.p, a.n, [&](const Field &f) { if (f.num == 1) floats(f, d.watts, 12, i); }); if (i == 12) d.at = now ? now : 1; }
    if (a.num == 3) each(a.p, a.n, [&](const Field &f) { if (f.num == 2) d.leftMin = f.val > 65535 ? 65535 : f.val; });
    if (a.num == 4) {
      d.gridW = 0;
      each(a.p, a.n, [&](const Field &f) { if (f.num == 1) d.gridW = number(f); if (f.num == 21) d.useW = number(f); });
    }
  });
}

inline void readSource(PanelData::Source &s, const uint8_t *p, size_t n) {
  each(p, n, [&](const Field &f) {
    if (f.num >= 2 && f.num <= 7) s.flags = (s.flags & ~(1 << (f.num - 2))) | (f.val ? 1 << (f.num - 2) : 0);
    if (f.num == 8) s.soc = f.val; if (f.num == 9) s.outW = number(f); if (f.num == 15) s.inW = f.val;
    if (f.num == 17) s.pvLow = f.val; if (f.num == 18) s.pvHigh = f.val;
  });
}

// One circuit's details: 1 its 240 V pair, 2 breaker amps, 3 icon, 4 name, 5 to 8 counters and state. The panel cuts its list into messages
// anywhere, even in the middle of a circuit, so each part is kept on its own. It writes zeros out, so a part that's missing just isn't in this piece.
inline void readInfo(PanelData::Info &o, const uint8_t *p, size_t n) {
  each(p, n, [&](const Field &g) {
    if (g.num == 1 && g.type == 2) { if (g.n > sizeof o.split) { o.odd = true; return; } memcpy(o.split, g.p, g.n); o.splitLen = g.n; }
    else if (g.num == 2 && g.type == 0) o.amps = g.val > 65535 ? 65535 : g.val;
    else if (g.num == 3 && g.type == 0) o.icon = g.val > 65535 ? 65535 : g.val;
    else if (g.num == 4 && g.type == 2) { if (g.n > 32) o.odd = true; }
    else { if (g.num < 5 || g.num > 8) o.odd = true; return; }   // something we don't know, so it must not be sent back
    if (!++o.heard[g.num - 1]) o.heard[g.num - 1] = 1;
  });
}
inline bool wholeInfo(const PanelData::Info &o) { return o.heard[0] && o.heard[1] && o.heard[2] && o.heard[3] && !o.odd; }
inline bool newerInfo(const PanelData::Info &o, const PanelData::Info &old) { for (int k = 0; k < 4; k++) if (o.heard[k] == old.heard[k]) return false; return true; }   // every part heard again
inline bool sameInfo(const PanelData::Info &a, const PanelData::Info &b) {
  return a.splitLen == b.splitLen && !memcmp(a.split, b.split, a.splitLen) && a.amps == b.amps && a.icon == b.icon && a.odd == b.odd;
}

// State and settings. Each message carries only a part, so nothing missing gets cleared.
inline void readPush(PanelData &d, const uint8_t *p, size_t n) {
  each(p, n, [&](const Field &a) {
    if (a.num == 9) d.powerSta = a.val;
    if (a.num == 63) d.reserve = a.val;
    if (a.type == 0) { if (a.num == 5) d.eps = a.val ? 1 : 0; if (a.num == 6) d.chargeMax = a.val; if (a.num == 7) d.chargeW = a.val; if (a.num == 10) d.mainA = a.val > 1000 ? 1000 : a.val; if (a.num == 61) d.mode = a.val;
      if (a.num == 11) d.genSet = a.val ? 1 : 0; if (a.num == 12) d.genW = a.val > 65000 ? 65000 : a.val; if (a.num == 70) d.genType = a.val & 127; if (a.num == 71) d.genMax = a.val > 65000 ? 65000 : a.val; }
    if (a.type != 2) return;
    if (a.num == 30) {   // LoadStrategyCfg: one entry per circuit, in order. Taken only when all 12 are there.
      uint8_t got[12] = {}; int count = 0; bool odd = false;
      each(a.p, a.n, [&](const Field &f) {
        if (f.num == 4 && f.type == 0) d.midLow = f.val > 100 ? 100 : f.val;
        if (f.num != 5 || f.type != 2) { if (f.num != 4 && !(f.num == 1 && f.val == 1) && (f.type != 0 || f.val)) odd = true; return; }
        uint8_t on = 0, place = 0, type = 0;
        each(f.p, f.n, [&](const Field &g) { if (g.num == 1) on = g.val ? 128 : 0; if (g.num == 2) place = g.val > 63 ? 63 : g.val; if (g.num == 3 && g.val) type = 64; if (g.num > 3) odd = true; });
        if (count < 12) got[count] = on | type | place;
        count++;
      });
      if (count == 12) { memcpy(d.prio, got, 12); d.prioOdd = odd; }
    }
    if (a.num == 80) each(a.p, a.n, [&](const Field &f) {
      if (f.num == 3) d.soc = f.val;
      if (f.num >= 60 && f.num <= 62) each(f.p, f.n, [&](const Field &g) { if (g.num == 2) d.src[f.num - 60].ctrl = g.val; if (g.num == 3) d.src[f.num - 60].force = g.val ? 2 : 1; });  // force: 0 not heard, 1 off, 2 on
      if (f.num >= 80 && f.num <= 82) readSource(d.src[f.num - 80], f.p, f.n);
    });
    if (a.num == 81) each(a.p, a.n, [&](const Field &h) {
      if (h.num == 1 && h.type == 2) each(h.p, h.n, [&](const Field &f) {
        if (f.type != 2) return;
        if (f.num >= 30 && f.num <= 41) { int i = f.num - 30; each(f.p, f.n, [&](const Field &g) {
          if (g.num == 1) each(g.p, g.n, [&](const Field &s) { if (s.num == 2) d.link[i] = s.val; });
          if (g.num == 2) d.amps[i] = g.val;
          if (g.num == 4) { size_t k = g.n < 32 ? g.n : 32; memcpy(d.name[i], g.p, k); d.name[i][k] = 0; }
        }); readInfo(d.info[i], f.p, f.n); }
        if (f.num >= 90 && f.num <= 101) each(f.p, f.n, [&](const Field &g) { if (g.num == 1) d.on[f.num - 90] = g.val; });
      });
    });
    if (a.num == 82) each(a.p, a.n, [&](const Field &f) { if (f.num == 2) d.gridSta = f.val; if (f.num == 3) d.gridV = f.val; });
  });
}

// The message that turns a circuit on or off. A 240 V load uses two linked circuits, which always switch together.
inline size_t switchMessage(int circuit, int link, bool on, uint8_t *out) {
  uint8_t in[16]; size_t n = 0;
  int a = circuit, b = link;
  if (b && b < a) { int t = a; a = b; b = t; }
  for (int c : {a, b}) if (c) {
    uint32_t key = (89 + c) << 3 | 2;   // circuit 1 is field 90
    in[n++] = (key & 127) | 128; in[n++] = key >> 7; in[n++] = 4;
    in[n++] = 0x08; in[n++] = on; in[n++] = 0x10; in[n++] = 1;   // state, and "switched by hand"
  }
  size_t k = 0;
  out[k++] = 0x8A; out[k++] = 0x05; out[k++] = n + 2; out[k++] = 0x0A; out[k++] = n;
  memcpy(out + k, in, n);
  return k + n;
}

// A new name for one circuit. Only the name differs from what the panel sent; its breaker size, 240 V pairing and icon go along
// unchanged, in case the panel takes the entry as a whole. Each half of a pair has its own name. out: 64 bytes. 0 = refused.
inline bool nameOk(const char *s) {
  size_t n = strlen(s); if (n < 1 || n > 30 || s[0] == ' ' || s[n - 1] == ' ') return false;
  for (; *s; s++) if (*s < 32 || *s > 126) return false;
  return true;
}
inline size_t nameMessage(const PanelData &d, int circuit, const char *text, uint8_t *out) {
  if (circuit < 1 || circuit > 12 || !nameOk(text)) return 0;
  const PanelData::Info &o = d.info[circuit - 1];
  if (!wholeInfo(o) || !o.amps || o.amps > 127 || o.icon > 127 || !d.name[circuit - 1][0]) return 0;
  uint8_t in[56]; size_t n = 0, len = strlen(text), k = 0;
  in[n++] = 0x0A; in[n++] = o.splitLen; memcpy(in + n, o.split, o.splitLen); n += o.splitLen;
  in[n++] = 0x10; in[n++] = o.amps;
  in[n++] = 0x18; in[n++] = o.icon;
  in[n++] = 0x22; in[n++] = len; memcpy(in + n, text, len); n += len;
  uint32_t key = (29 + circuit) << 3 | 2;   // circuit 1 is field 30
  out[k++] = 0x8A; out[k++] = 0x05; out[k++] = n + 5; out[k++] = 0x0A; out[k++] = n + 3;
  out[k++] = (key & 127) | 128; out[k++] = key >> 7; out[k++] = n;
  memcpy(out + k, in, n);
  return k + n;
}

// The message that starts or stops charging a source from the grid. Starting also turns the smart modes off, as the app does.
inline size_t chargeMessage(int source, bool on, uint8_t *out) {
  size_t k = 0;
  out[k++] = 0x88 + 8 * source; out[k++] = 0x01; out[k++] = on;   // source 1 is field 18
  if (on) { out[k++] = 0xE8; out[k++] = 0x03; out[k++] = 0; }     // field 61, smart_backup_mode: none
  return k;
}

// Self-powered also turns EPS off, as the app does. Backup is mode "none"; EPS then goes on in a message of its own,
// because the panel can report a false grid outage when both arrive together.
inline size_t selfPoweredMessage(uint8_t *out) { const uint8_t m[] = {0x28, 0, 0xE8, 0x03, 2}; memcpy(out, m, sizeof m); return sizeof m; }
inline size_t backupMessage(uint8_t *out) { const uint8_t m[] = {0xE8, 0x03, 0}; memcpy(out, m, sizeof m); return sizeof m; }
inline size_t epsOnMessage(uint8_t *out) { const uint8_t m[] = {0x28, 1}; memcpy(out, m, sizeof m); return sizeof m; }
inline size_t reserveMessage(uint8_t percent, uint8_t *out) { const uint8_t m[] = {0xF8, 0x03, percent}; memcpy(out, m, sizeof m); return sizeof m; }

// How fast (500 to 7200 W, in hundreds) and how far (80 to 100%) the panel charges the Delta Pro Ultra from the grid. Same limits as the app's.
inline bool powerOk(int hundreds) { return hundreds >= 5 && hundreds <= 72; }
inline bool limitOk(int percent) { return percent >= 80 && percent <= 100; }
inline size_t chargePowerMessage(uint8_t hundreds, uint8_t *out) { if (!powerOk(hundreds)) return 0; uint16_t w = hundreds * 100; const uint8_t m[] = {0x38, uint8_t((w & 127) | 128), uint8_t(w >> 7)}; memcpy(out, m, sizeof m); return sizeof m; }
inline size_t chargeLimitMessage(uint8_t percent, uint8_t *out) { if (!limitOk(percent)) return 0; const uint8_t m[] = {0x30, percent}; memcpy(out, m, sizeof m); return sizeof m; }

// The outage priority list, as the EcoFlow app writes it. The place says which group a circuit is in:
// 1-12 must have, 13-24 nice to have (both switched on in the list), 25 and up non-priority. Places run on inside a group,
// and a 240 V pair uses two. group: 0 non-priority, 1 nice to have, 2 must have; the circuit goes to the end of it.
inline int prioGroup(uint8_t p) { int k = p & 63; return k < 1 ? -1 : k <= 12 ? 2 : k <= 24 ? 1 : 0; }
inline bool newList(const PanelData &d, int circuit, int group, uint8_t out[12]) {
  if (circuit < 1 || circuit > 12 || group < 0 || group > 2 || d.prioOdd) return false;
  int g[12], at[12], who = circuit - 1;
  for (int i = 0; i < 12; i++) {
    g[i] = prioGroup(d.prio[i]); at[i] = d.prio[i] & 63;
    // only a list that looks exactly like the ones the app writes is changed
    if (g[i] < 0 || (d.prio[i] & 64) || !(d.prio[i] & 128) != !g[i] || d.link[i] > 12 || d.link[i] == i + 1) return false;
    if (d.link[i] && (d.link[d.link[i] - 1] != i + 1 || d.prio[d.link[i] - 1] != d.prio[i])) return false;
  }
  if (g[who] == group) { memcpy(out, d.prio, 12); return true; }
  for (int i : {who, (int)d.link[who] - 1}) if (i >= 0) { g[i] = group; at[i] = 99; }
  static const uint8_t first[3] = {25, 13, 1};
  for (int k = 0; k < 3; k++) {
    int place = first[k]; bool done[12] = {};
    for (;;) {
      int next = -1;
      for (int i = 0; i < 12; i++) if (g[i] == k && !done[i] && (next < 0 || at[i] < at[next])) next = i;
      if (next < 0) break;
      int pair = d.link[next] - 1;
      for (int i : {next, pair}) if (i >= 0) { out[i] = place | (k ? 128 : 0); done[i] = true; }
      place += pair >= 0 ? 2 : 1;
    }
    if (k && place > first[k] + 12) return false;
  }
  return true;
}
inline size_t listMessage(const uint8_t prio[12], uint8_t mid, uint8_t *out) {   // out: 80 bytes. LoadStrategyCfg, field 30
  size_t k = 3; out[0] = 0xF2; out[1] = 0x01;
  out[k++] = 0x08; out[k++] = 1; out[k++] = 0x20; out[k++] = mid;
  for (int i = 0; i < 12; i++) {
    bool on = prio[i] & 128;
    out[k++] = 0x2A; out[k++] = on ? 4 : 2; if (on) { out[k++] = 0x08; out[k++] = 1; }
    out[k++] = 0x10; out[k++] = prio[i] & 63;
  }
  out[2] = k - 3; return k;
}
// The generator settings: how fast it charges the battery (500 to 5000 W) and the most it can give (3 to 12 kW), as in the app.
inline bool genOk(int hundreds) { return hundreds >= 5 && hundreds <= 50; }
inline bool genMaxOk(int hundreds) { return hundreds >= 30 && hundreds <= 120; }
inline size_t genMessage(uint8_t hundreds, uint8_t *out) { if (!genOk(hundreds)) return 0; uint16_t w = hundreds * 100; const uint8_t m[] = {0x60, uint8_t((w & 127) | 128), uint8_t(w >> 7)}; memcpy(out, m, sizeof m); return sizeof m; }
inline size_t genMaxMessage(uint8_t hundreds, uint8_t *out) { if (!genMaxOk(hundreds)) return 0; uint16_t w = hundreds * 100; const uint8_t m[] = {0xB8, 0x04, uint8_t((w & 127) | 128), uint8_t(w >> 7)}; memcpy(out, m, sizeof m); return sizeof m; }

// To the hub, message type 3. The hub's copy of this layout is PANEL in lora_hub.py.
struct __attribute__((packed)) Wire {
  uint8_t version, age, heapK; int8_t bt, powerSta, gridSta; uint8_t gridV; int8_t soc; uint8_t reserve;
  int16_t gridW, useW; uint16_t leftMin; int8_t on[12]; int16_t w[12];
  struct __attribute__((packed)) { uint8_t flags, soc, ctrl; int16_t outW, inW, pvLow, pvHigh; } src[3];
  int8_t mode, eps; uint8_t chargeMax; uint16_t chargeW;   // new in version 2
  uint8_t midLow, prio[12];   // new in version 3; version 4 has the same layout and means the board can set the charging power and limit
  uint16_t genW, genMax; int8_t genType, genSet; uint8_t odd;   // new in version 5; 65535 and -1 = not heard
  uint16_t mainA;   // new in version 6, which also means the board can rename circuits
};
static_assert(sizeof(Wire) <= 170, "must fit one radio message");
inline int16_t clip(float v) { return v > 32767 ? 32767 : v < -32768 ? -32768 : (int16_t)(v < 0 ? v - .5f : v + .5f); }
inline size_t pack(const PanelData &d, uint32_t ageS, int bt, uint32_t heap, uint8_t *out) {
  Wire w = {};
  w.version = 6; w.mainA = d.mainA; w.genW = d.genW; w.genMax = d.genMax; w.genType = d.genType; w.genSet = d.genSet; w.odd = d.prioOdd; w.midLow = d.midLow; memcpy(w.prio, d.prio, 12); w.mode = d.mode; w.eps = d.eps; w.chargeMax = d.chargeMax; w.chargeW = d.chargeW; w.age = ageS > 255 ? 255 : ageS; w.heapK = heap / 1024 > 255 ? 255 : heap / 1024; w.bt = bt; w.powerSta = d.powerSta; w.gridSta = d.gridSta; w.gridV = d.gridV; w.soc = d.soc;
  w.reserve = d.reserve; w.gridW = clip(d.gridW); w.useW = clip(d.useW); w.leftMin = d.leftMin;
  for (int i = 0; i < 12; i++) { w.on[i] = d.on[i]; w.w[i] = clip(d.watts[i]); }
  for (int i = 0; i < 3; i++) {
    auto &s = d.src[i]; w.src[i].flags = s.flags; w.src[i].soc = s.soc; w.src[i].ctrl = (s.ctrl & 15) | s.force << 4;
    w.src[i].outW = clip(s.outW); w.src[i].inW = clip(s.inW); w.src[i].pvLow = clip(s.pvLow); w.src[i].pvHigh = clip(s.pvHigh);
  }
  memcpy(out, &w, sizeof w);
  return sizeof w;
}
// Names, message type 4: first circuit, then linked circuit, amps, length and text for each. Returns where to go on, 0 when done.
inline int packNames(const PanelData &d, int from, uint8_t *out, size_t max, size_t &n) {
  out[0] = from; n = 1;
  int i = from;
  for (; i < 12; i++) {
    size_t k = strlen(d.name[i]);
    if (n + 3 + k > max) break;
    out[n++] = d.link[i]; out[n++] = d.amps[i]; out[n++] = k; memcpy(out + n, d.name[i], k); n += k;
  }
  return i < 12 ? i : 0;
}
}
