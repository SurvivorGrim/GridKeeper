// Link to an EcoFlow Smart Home Panel 2 over Bluetooth. Sends the login, the time, "send me your settings" and the
// receipts the panel expects. The only thing here that changes anything is switchCircuit().
// Protocol from github.com/rabits/ha-ef-ble.
#pragma once
#include <Arduino.h>
#include <NimBLEDevice.h>
#include <freertos/stream_buffer.h>
#include <mbedtls/aes.h>
#include <mbedtls/md5.h>
#include <ecc160.h>
#include "panel.h"
#include "ecoflow_keys.h"

namespace ecoflow {
NimBLEClient *client = nullptr;
NimBLERemoteCharacteristic *tx = nullptr;
StreamBufferHandle_t inbox = nullptr;
String stage = "starting";
uint8_t key[16], iv[16], acc[3000], serial[17];
size_t accN = 0;
volatile uint32_t timeSet = 0, timeBase = 0; volatile int16_t zone = 0;   // clock from the hub: Unix time, and when we got it

uint32_t utc() { return timeBase + (millis() - timeSet) / 1000; }
bool haveTime() { return timeBase != 0; }

uint8_t crc8(const uint8_t *p, size_t n) { uint8_t c = 0; while (n--) { c ^= *p++; for (int i = 0; i < 8; i++) c = c & 0x80 ? c << 1 ^ 7 : c << 1; } return c; }
uint16_t crc16(const uint8_t *p, size_t n) { uint16_t c = 0; while (n--) { c ^= *p++; for (int i = 0; i < 8; i++) c = c & 1 ? c >> 1 ^ 0xA001 : c >> 1; } return c; }
int rng(uint8_t *p, unsigned n) { esp_fill_random(p, n); return 1; }
void onNotify(NimBLERemoteCharacteristic *, uint8_t *p, size_t n, bool) { xStreamBufferSend(inbox, p, n, 0); }

void aes(int mode, const uint8_t *in, size_t n, uint8_t *out) {
  uint8_t v[16]; memcpy(v, iv, 16);
  mbedtls_aes_context a; mbedtls_aes_init(&a);
  if (mode == MBEDTLS_AES_ENCRYPT) mbedtls_aes_setkey_enc(&a, key, 128); else mbedtls_aes_setkey_dec(&a, key, 128);
  mbedtls_aes_crypt_cbc(&a, mode, n, v, in, out); mbedtls_aes_free(&a);
}

bool sendFrame(uint8_t type, const uint8_t *p, size_t n) {
  static uint8_t f[1400];
  if (n + 8 > sizeof f) return false;
  f[0] = f[1] = 0x5A; f[2] = type << 4; f[3] = 1; f[4] = (n + 2) & 255; f[5] = (n + 2) >> 8;
  memcpy(f + 6, p, n);
  uint16_t c = crc16(f, n + 6); f[n + 6] = c & 255; f[n + 7] = c >> 8;
  return client->isConnected() && tx->writeValue(f, n + 8, true);
}

bool send(uint8_t dst, uint8_t set, uint8_t id, const uint8_t *p, size_t n, uint8_t version, const uint8_t *seq = nullptr) {
  static uint8_t b[1300], e[1300];
  if (n + 40 > sizeof b) return false;
  b[0] = 0xAA; b[1] = version; b[2] = n & 255; b[3] = n >> 8; b[4] = crc8(b, 4); b[5] = 0x0D;
  if (seq) memcpy(b + 6, seq, 4); else memset(b + 6, 0, 4);
  b[10] = b[11] = 0; b[12] = 0x21; b[13] = dst; b[14] = b[15] = 1; b[16] = set; b[17] = id;
  memcpy(b + 18, p, n); n += 18;
  uint16_t c = crc16(b, n); b[n++] = c & 255; b[n++] = c >> 8;
  uint8_t pad = 16 - n % 16; memset(b + n, pad, pad); n += pad;
  aes(MBEDTLS_AES_ENCRYPT, b, n, e);
  return sendFrame(1, e, n);
}

// Waits for the next whole frame of the given type (0 = plain, 1 = encrypted). Returns its length in out, or 0.
size_t frame(uint8_t type, uint8_t *out, size_t max, uint32_t ms) {
  uint32_t t = millis();
  for (;;) {
    size_t at = 0;
    while (accN - at >= 8) {
      if (acc[at] != 0x5A || acc[at + 1] != 0x5A) { at++; continue; }
      size_t n = acc[at + 4] | acc[at + 5] << 8;
      if (n < 2 || n + 6 > sizeof acc) { at += 2; continue; }
      if (accN - at < n + 6) break;
      const uint8_t *f = acc + at;
      if (crc16(f, n + 4) != (f[n + 4] | f[n + 5] << 8)) { at += 2; continue; }
      bool mine = f[2] >> 4 == type && n - 2 <= max;
      if (mine) memcpy(out, f + 6, n - 2);
      at += n + 6;
      if (mine) { memmove(acc, acc + at, accN - at); accN -= at; return n - 2; }
    }
    memmove(acc, acc + at, accN - at); accN -= at;
    if (accN == sizeof acc) accN = 0;
    if (millis() - t >= ms || !client->isConnected()) return 0;
    accN += xStreamBufferReceive(inbox, acc + accN, sizeof acc - accN, pdMS_TO_TICKS(200));
  }
}

struct Packet { uint8_t src, set, id, version, seq[4]; const uint8_t *p; size_t n; };
bool receive(Packet &k, uint32_t ms) {
  static uint8_t e[2100], b[2100];
  uint32_t t = millis();
  while (millis() - t < ms) {
    size_t n = frame(1, e, sizeof e, ms - (millis() - t)) & ~15;
    if (!n) { if (!client->isConnected()) return false; continue; }
    aes(MBEDTLS_AES_DECRYPT, e, n, b);
    size_t len = b[2] | b[3] << 8, head = (b[1] & 15) == 2 ? 16 : 18;
    if (b[0] != 0xAA || crc8(b, 4) != b[4] || head + len > n) continue;
    k.src = b[12]; k.set = b[head - 2]; k.id = b[head - 1]; k.version = b[1]; memcpy(k.seq, b + 6, 4);
    k.p = b + head; k.n = len;
    if ((k.version & 0x10) && len >= 2 && k.p[len - 1] == 0xBB && k.p[len - 2] == 0xBB) k.n -= 2;
    return true;
  }
  return false;
}

void sendTime() {
  uint32_t now = utc(); uint8_t u[8] = {0x08}, r[6]; size_t n = 1;
  for (uint32_t v = now;; v >>= 7) { u[n++] = (v & 0x7F) | (v > 0x7F ? 0x80 : 0); if (v <= 0x7F) break; }
  send(0x0B, 0x01, 0x55, u, n, 0x13);
  memcpy(r, &now, 4); r[4] = (int8_t)(zone / 60); r[5] = (int8_t)(zone % 60 * 100 / 60);
  send(0x35, 0x01, 0x52, r, 6, 3); send(0x35, 0x01, 0x53, r, 6, 3);
}

// The panel's serial number is in its Bluetooth announcement, and the login needs it.
bool locate(const std::string &mac, NimBLEAddress &addr) {
  auto *scan = NimBLEDevice::getScan(); scan->setActiveScan(true);
  NimBLEScanResults all = scan->getResults(6000, false);
  bool ok = false;
  for (int i = 0; i < all.getCount() && !ok; i++) {
    auto *d = all.getDevice(i);
    if (d->getAddress().toString() != mac) continue;
    for (int j = 0; j < d->getManufacturerDataCount(); j++) {
      std::string m = d->getManufacturerData(j);
      if (m.size() < 19 || (uint8_t)m[0] != 0xB5 || (uint8_t)m[1] != 0xB5) continue;
      memcpy(serial, m.data() + 3, 16); serial[16] = 0; addr = d->getAddress(); ok = true;
    }
  }
  scan->clearResults();
  return ok;
}

bool open(const std::string &mac, const String &user) {
  if (!inbox) { inbox = xStreamBufferCreate(8192, 1); uECC_set_rng(rng); }
  xStreamBufferReset(inbox); accN = 0; tx = nullptr;
  if (!client) { client = NimBLEDevice::createClient(); client->setConnectTimeout(10000); }
  NimBLEAddress addr;
  stage = "looking";
  if (!locate(mac, addr)) { stage = "not found"; return false; }
  stage = "connecting";
  if (!client->connect(addr)) { stage = "no answer"; return false; }
  NimBLERemoteCharacteristic *rx = nullptr;
  for (auto *s : client->getServices(true)) {
    if (auto *x = s->getCharacteristic(NimBLEUUID("00000003-0000-1000-8000-00805f9b34fb"))) rx = x;
    if (auto *x = s->getCharacteristic(NimBLEUUID("00000002-0000-1000-8000-00805f9b34fb"))) tx = x;
  }
  if (!rx || !tx || !rx->subscribe(true, onNotify)) { stage = "wrong device"; return false; }

  stage = "login 1";
  uECC_Curve curve = uECC_secp160r1();
  uint8_t priv[21], msg[42] = {1, 0}, shared[20], d[200]; size_t n;
  if (!uECC_make_key(msg + 2, priv, curve) || !sendFrame(0, msg, 42)) return false;
  do n = frame(0, d, sizeof d, 6000); while (n && d[0] != 1);
  if (n < 43 || !uECC_valid_public_key(d + 3, curve) || !uECC_shared_secret(d + 3, priv, shared, curve)) return false;
  mbedtls_md5_ret(shared, 20, iv); memcpy(key, shared, 16);

  stage = "login 2";
  uint8_t two = 2, plain[192], mix[32];
  if (!sendFrame(0, &two, 1)) return false;
  do n = frame(0, d, sizeof d, 6000); while (n && d[0] != 2);
  if (n < 33) return false;
  aes(MBEDTLS_AES_DECRYPT, d + 1, (n - 1) & ~15, plain);
  uint32_t pos = plain[16] * 16 + ((plain[17] - 1) & 255) * 256;
  if (pos + 16 > sizeof ECOFLOW_KEYS) return false;
  memcpy(mix, ECOFLOW_KEYS + pos, 16); memcpy(mix + 16, plain, 16);
  mbedtls_md5_ret(mix, 32, key);

  stage = "login 3";
  Packet k;
  if (!send(0x35, 0x35, 0x89, nullptr, 0, 3)) return false;
  do if (!receive(k, 6000)) return false; while (k.src != 0x35 || k.set != 0x35);
  String who = user + (char *)serial; uint8_t h[16]; char hex[33];
  mbedtls_md5_ret((const uint8_t *)who.c_str(), who.length(), h);
  for (int i = 0; i < 16; i++) sprintf(hex + 2 * i, "%02X", h[i]);
  if (!send(0x35, 0x35, 0x86, (uint8_t *)hex, 32, 3)) return false;
  uint32_t t = millis();
  do {
    if (millis() - t > 8000 || !receive(k, 6000)) return false;
    if (k.set == 0x01 && k.id == 0x52 && !k.n) sendTime();
  } while (k.src != 0x35 || k.set != 0x35 || k.id != 0x86);
  if (k.n && k.p[0]) { stage = "login refused"; return false; }
  stage = "connected";
  return true;
}

bool switchCircuit(int circuit, int link, bool on) {
  uint8_t m[40]; size_t n = panel::switchMessage(circuit, link, on, m);
  return send(0x0B, 0x0C, 0x21, m, n, 0x13);
}

bool forceCharge(int source, bool on) {
  uint8_t m[8]; size_t n = panel::chargeMessage(source, on, m);
  return send(0x0B, 0x0C, 0x21, m, n, 0x13);
}

bool config(size_t (*build)(uint8_t *)) { uint8_t m[8]; size_t n = build(m); return send(0x0B, 0x0C, 0x21, m, n, 0x13); }
bool setNumber(size_t (*build)(uint8_t, uint8_t *), uint8_t v) { uint8_t m[8]; size_t n = build(v, m); return n && send(0x0B, 0x0C, 0x21, m, n, 0x13); }
bool setList(const uint8_t prio[12], uint8_t mid) { uint8_t m[80]; size_t n = panel::listMessage(prio, mid, m); return send(0x0B, 0x0C, 0x21, m, n, 0x13); }
bool setName(const PanelData &d, int circuit, const char *text) { uint8_t m[128]; size_t n = panel::nameMessage(d, circuit, text, m); return n && send(0x0B, 0x0C, 0x21, m, n, 0x13); }
bool askAll() { const uint8_t want[2] = {0x70, 0x01}; return send(0x0B, 0x0C, 0x21, want, 2, 0x13); }   // the panel sends all its settings again
bool setReserve(uint8_t percent) { uint8_t m[8]; size_t n = panel::reserveMessage(percent, m); return send(0x0B, 0x0C, 0x21, m, n, 0x13); }

// Handles messages for up to ms. Returns false once the link is gone or the panel has gone quiet.
bool poll(PanelData &d, uint32_t ms) {
  uint32_t t = millis(); Packet k;
  while (millis() - t < ms) {
    if (!receive(k, 200)) { if (!client->isConnected()) return false; continue; }
    if (k.src == 0x0B && k.set == 0x0C && (k.id == 0x01 || k.id == 0x20)) {
      if (k.id == 0x01) panel::readTime(d, k.p, k.n, millis()); else panel::readPush(d, k.p, k.n);
      send(k.src, k.set, k.id, k.p, k.n, k.version, k.seq);   // a receipt; without these it stops sending
    } else if (k.src == 0x35 && k.set == 0x01 && k.id == 0x52 && !k.n) sendTime();
    else if (k.src == 0x0B && k.set == 0x01 && k.id == 0x55) { const uint8_t want[2] = {0x70, 0x01}; send(0x0B, 0x0C, 0x21, want, 2, 0x13); }
  }
  return true;
}
}
