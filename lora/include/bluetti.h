// Reads a Bluetti over Bluetooth: handshake, then Modbus "read registers" (function 3).
// It can change only the working mode, charge range, charging speed and grid input current, see bluetti_mode.h.
// Handshake ported from bluetti-bt-lib (MIT, Patrick762), based on nhurman/bluetti_mqtt.
#pragma once
#include <Arduino.h>
#include <NimBLEDevice.h>
#include <mbedtls/aes.h>
#include <mbedtls/ecdh.h>
#include <mbedtls/ecdsa.h>
#include <mbedtls/md5.h>
#include <mbedtls/sha256.h>
#include <esp_random.h>
#include "bluetti_mode.h"

#ifndef SETTLE_MS
#define SETTLE_MS 300
#endif

struct BluettiData {
  bool valid = false;
  uint32_t at = 0;      // millis() of the last full reading
  int soc, left, dcOut, acOut, dcIn, acIn, volts, ac, dc, charge, mode, low, high, amps, amps2, rssi, ecoAc = -1, ecoDc = -1, screen = -1;
};

namespace bluetti {
const uint8_t LOCAL_KEY[16] = {0x45,0x9F,0xC5,0x35,0x80,0x89,0x41,0xF1,0x70,0x91,0xE0,0x99,0x3E,0xE3,0xE9,0x3D};
const char *L1 = "4F19A16E3E87BDD9BD24D3E5495B88041511943CBC8B969ADE9641D0F56AF337";
const char *K2X = "A73ABF5D2232C8C1C72E68304343C272495E3A8FD6F30EA96DE2F4B3CE60B251";
const char *K2Y = "EE21AC667CF8A71E18B46B664EAEFFE3C489F24F695B6411DB7E22CCC85A8594";

struct Chunk { uint16_t n; uint8_t d[512]; };
QueueHandle_t inbox;
NimBLEClient *client = nullptr;
NimBLERemoteCharacteristic *tx = nullptr;
uint8_t iv0[16], key0[16], key[32], peer[64];
bool haveKey0 = false, answered = false, ready = false;
mbedtls_mpi myKey;
uint8_t acc[600]; size_t accN = 0;
String stage = "starting";

int rng(void *, unsigned char *p, size_t n) { esp_fill_random(p, n); return 0; }

void onNotify(NimBLERemoteCharacteristic *, uint8_t *d, size_t n, bool) {
  static Chunk c;
  if (n > sizeof c.d) return;
  c.n = n; memcpy(c.d, d, n);
  xQueueSend(inbox, &c, 0);
}

bool cbc(int mode, const uint8_t *k, int bits, const uint8_t *iv, const uint8_t *in, uint8_t *out, size_t n) {
  uint8_t v[16]; memcpy(v, iv, 16);
  mbedtls_aes_context a; mbedtls_aes_init(&a);
  if (mode == MBEDTLS_AES_ENCRYPT) mbedtls_aes_setkey_enc(&a, k, bits); else mbedtls_aes_setkey_dec(&a, k, bits);
  int e = mbedtls_aes_crypt_cbc(&a, mode, n, v, in, out);
  mbedtls_aes_free(&a);
  return e == 0;
}

bool sendEncrypted(const uint8_t *msg, size_t n) {
  uint8_t plain[256] = {0}, out[270], iv[16];
  if (n > 240) return false;
  memcpy(plain, msg, n);
  size_t pad = (n + 15) / 16 * 16, h = 2;
  out[0] = n >> 8; out[1] = n;
  if (ready) { esp_fill_random(out + 2, 4); mbedtls_md5_ret(out + 2, 4, iv); h = 6; } else memcpy(iv, iv0, 16);
  if (!cbc(MBEDTLS_AES_ENCRYPT, ready ? key : key0, ready ? 256 : 128, iv, plain, out + h, pad)) return false;
  return tx->writeValue(out, h + pad, tx->canWrite());
}

size_t frame(const uint8_t *body, size_t n, uint8_t *out) {
  uint16_t sum = 0;
  for (size_t i = 0; i < n; i++) sum += body[i];
  out[0] = out[1] = 0x2A; memcpy(out + 2, body, n);
  out[2 + n] = sum >> 8; out[3 + n] = sum;
  return n + 4;
}

// Checks the unit's signed key, then answers with our own signed key.
bool answerKey(const uint8_t *data, size_t n) {
  if (n != 128) return false;
  uint8_t buf[80], hash[32], body[130];
  mbedtls_ecp_group g; mbedtls_ecp_point q, mine; mbedtls_mpi r, s, d;
  mbedtls_ecp_group_init(&g); mbedtls_ecp_point_init(&q); mbedtls_ecp_point_init(&mine);
  mbedtls_mpi_init(&r); mbedtls_mpi_init(&s); mbedtls_mpi_init(&d);
  bool ok = false;
  do {
    if (mbedtls_ecp_group_load(&g, MBEDTLS_ECP_DP_SECP256R1) || mbedtls_ecp_point_read_string(&q, 16, K2X, K2Y)) break;
    memcpy(buf, data, 64); memcpy(buf + 64, iv0, 16); mbedtls_sha256_ret(buf, 80, hash, 0);
    mbedtls_mpi_read_binary(&r, data + 64, 32); mbedtls_mpi_read_binary(&s, data + 96, 32);
    if (mbedtls_ecdsa_verify(&g, hash, 32, &q, &r, &s)) { stage = "bad signature"; break; }
    memcpy(peer, data, 64);
    if (mbedtls_ecp_gen_keypair(&g, &myKey, &mine, rng, nullptr)) break;
    body[0] = 5; body[1] = 0x80;
    mbedtls_mpi_write_binary(&mine.X, body + 2, 32); mbedtls_mpi_write_binary(&mine.Y, body + 34, 32);
    memcpy(buf, body + 2, 64); mbedtls_sha256_ret(buf, 80, hash, 0);
    if (mbedtls_mpi_read_string(&d, 16, L1) || mbedtls_ecdsa_sign(&g, &r, &s, &d, hash, 32, rng, nullptr)) break;
    mbedtls_mpi_write_binary(&r, body + 66, 32); mbedtls_mpi_write_binary(&s, body + 98, 32);
    uint8_t msg[134];
    ok = sendEncrypted(msg, frame(body, 130, msg));
#ifdef CYCLE_TEST
    Serial.printf("  hs %lu: key sent, ok %d, my X %02x Y %02x r %02x s %02x\n", millis() % 100000, ok, body[2], body[34], body[66], body[98]);
#endif
  } while (false);
  mbedtls_ecp_group_free(&g); mbedtls_ecp_point_free(&q); mbedtls_ecp_point_free(&mine);
  mbedtls_mpi_free(&r); mbedtls_mpi_free(&s); mbedtls_mpi_free(&d);
  return ok;
}

bool finishKey() {
  uint8_t point[65] = {4}; memcpy(point + 1, peer, 64);
  mbedtls_ecp_group g; mbedtls_ecp_point q; mbedtls_mpi z;
  mbedtls_ecp_group_init(&g); mbedtls_ecp_point_init(&q); mbedtls_mpi_init(&z);
  bool ok = !mbedtls_ecp_group_load(&g, MBEDTLS_ECP_DP_SECP256R1) && !mbedtls_ecp_point_read_binary(&g, &q, point, 65) &&
            !mbedtls_ecp_check_pubkey(&g, &q) && !mbedtls_ecdh_compute_shared(&g, &z, &q, &myKey, rng, nullptr) &&
            !mbedtls_mpi_write_binary(&z, key, 32);
#ifdef CYCLE_TEST
  Serial.printf("  hs: shared ok %d, first byte %02x last %02x\n", ok, key[0], key[31]);
#endif
  mbedtls_ecp_group_free(&g); mbedtls_ecp_point_free(&q); mbedtls_mpi_free(&z);
  // About 1 login in 256 gives a key starting with a zero byte. The one time we saw that, the unit went silent
  // (it probably drops the zero), so log in again with a new key rather than wait for the reads to time out.
  return ok && key[0];
}

// Waits for one complete message; handles handshake messages itself. Returns the plain length of anything else.
int receive(uint8_t *out, uint32_t ms) {
  static Chunk c;
  uint32_t t = millis();
  while (millis() - t < ms) {
    if (!client->isConnected()) return -1;
    if (!xQueueReceive(inbox, &c, pdMS_TO_TICKS(100))) continue;
#ifdef CYCLE_TEST
    if (!ready) Serial.printf("  hs %lu: %u bytes %02x%02x%02x%02x\n", millis() % 100000, c.n, c.d[0], c.d[1], c.d[2], c.d[3]);
#endif
    const uint8_t *m = c.d; size_t n = c.n;
    if (!accN && n >= 6 && m[0] == 0x2A && m[1] == 0x2A) {
      if (m[2] == 1 && n == 10) {
        uint8_t rev[4] = {m[7], m[6], m[5], m[4]}, body[6] = {2, 4}, msg[10];
        mbedtls_md5_ret(rev, 4, iv0);
        for (int i = 0; i < 16; i++) key0[i] = iv0[i] ^ LOCAL_KEY[i];
        haveKey0 = true;
        memcpy(body + 2, iv0 + 8, 4); frame(body, 6, msg);
        tx->writeValue(msg, 10, tx->canWrite());
        stage = "handshake 1";
      }
      continue;
    }
    if (!haveKey0) continue;
    if (accN + n > sizeof acc) { accN = 0; continue; }
    memcpy(acc + accN, m, n); accN += n;
    size_t len = acc[0] << 8 | acc[1], h = ready ? 6 : 2, pad = (len + 15) / 16 * 16;
    if (accN < 2 || accN < h + pad) continue;
    accN = 0;
    uint8_t iv[16]; static uint8_t plain[600];
    if (!len || h + pad > sizeof acc) continue;
    if (ready) mbedtls_md5_ret(acc + 2, 4, iv); else memcpy(iv, iv0, 16);
    if (!cbc(MBEDTLS_AES_DECRYPT, ready ? key : key0, ready ? 256 : 128, iv, acc + h, plain, pad)) continue;
    if (ready && len > 1 && !(plain[0] == 1 || plain[0] == 0x2A)) Serial.printf("odd reply, %u bytes starting %02x%02x\n", len, plain[0], plain[1]);
    if (len >= 6 && plain[0] == 0x2A && plain[1] == 0x2A) {
#ifdef CYCLE_TEST
      Serial.printf("  hs %lu: inner type %u len %u crc-ok %d\n", millis() % 100000, plain[2], len, 1);
#endif
      if (plain[2] == 4) {
        // The unit repeats this if we're slow. Answering again would make a second key and leave the two sides
        // disagreeing, which looks like a connection that never replies. So: one answer per login.
        if (answered) continue;
        answered = true; stage = "handshake 2";
        if (!answerKey(plain + 4, len - 6)) return -1;
      }
      else if (plain[2] == 6) { if (plain[4] || !finishKey()) return -1; ready = true; stage = "connected"; return 0; }
      continue;
    }
    memcpy(out, plain, len);
    return len;
  }
  return -2;
}

uint16_t crc(const uint8_t *p, size_t n) { return modbusCrc(p, n); }

bool readRegs(uint16_t addr, uint8_t count, uint16_t *v) {
  static uint8_t r[600];
  uint8_t q[8] = {1, 3, uint8_t(addr >> 8), uint8_t(addr), 0, count};
  uint16_t c = crc(q, 6); q[6] = c; q[7] = c >> 8;
  for (int attempt = 0; attempt < 2 && client->isConnected(); attempt++) {
    xQueueReset(inbox); accN = 0;  // drop leftovers from an earlier request
    bool sent = sendEncrypted(q, 8);
    int n = sent ? receive(r, 3000) : -3;
    if (n == 5 + 2 * count && r[1] == 3 && r[2] == 2 * count && crc(r, n - 2) == (r[n - 2] | r[n - 1] << 8)) {
      for (int i = 0; i < count; i++) v[i] = r[3 + 2 * i] << 8 | r[4 + 2 * i];
      return true;
    }
    Serial.printf("read %u failed: result %d, partial %u, mtu %u, up %lu\n", addr, n, accN, client->getMTU(), millis() / 1000);
    delay(300);
  }
  return false;
}

// Sent once, never repeated. The caller reads the setting back to learn what happened.
void writeSetting(int reg, int v) {
  static uint8_t r[600];
  uint8_t q[8];
  if (!settingMessage(reg, v, q)) return;
  xQueueReset(inbox); accN = 0;
  int n = sendEncrypted(q, 8) ? receive(r, 3000) : -3;
  Serial.printf("setting %d = %d written: reply %d bytes, function %d\n", reg, v, n, n > 1 ? r[1] : 0);
}

// The unit is given as an address, or as "name:AP300" for one whose Bluetooth name starts that way.
bool locate(const std::string &unit, NimBLEAddress &out) {
  static NimBLEAddress found; static std::string foundFor; static int uses = 0;
  if (unit.rfind("name:", 0)) { out = NimBLEAddress(unit, BLE_ADDR_PUBLIC); return true; }
  if (foundFor != unit || uses++ > 5) {   // look again now and then, in case the unit was replaced
    foundFor.clear(); uses = 0;
    auto *scan = NimBLEDevice::getScan(); scan->setActiveScan(true);
    NimBLEScanResults all = scan->getResults(6000, false);
    int best = -999;
    for (int i = 0; i < all.getCount(); i++) {
      auto *d = all.getDevice(i);
      if (d->getName().rfind(unit.substr(5), 0) || d->getRSSI() <= best) continue;
      best = d->getRSSI(); found = d->getAddress(); foundFor = unit;
    }
    scan->clearResults();
    if (foundFor.empty()) return false;
    Serial.printf("found %s at %s, %d dBm\n", unit.c_str() + 5, found.toString().c_str(), best);
  }
  out = found;
  return true;
}

bool open(const std::string &mac) {
  if (!inbox) { inbox = xQueueCreate(6, sizeof(Chunk)); mbedtls_mpi_init(&myKey); }
  xQueueReset(inbox); accN = 0; haveKey0 = answered = ready = false; tx = nullptr;
  if (!client) { client = NimBLEDevice::createClient(); client->setConnectTimeout(10000); }
  NimBLEAddress addr;
  stage = "looking";
  if (!locate(mac, addr)) { stage = "not found"; return false; }
  stage = "connecting";
  if (!client->connect(addr)) { stage = "not found"; return false; }
  NimBLERemoteCharacteristic *rx = nullptr;
  for (auto *s : client->getServices(true)) {
    if (auto *x = s->getCharacteristic("ff01")) rx = x;
    if (auto *x = s->getCharacteristic("ff02")) tx = x;
  }
  if (!rx || !tx || !rx->subscribe(true, onNotify)) { stage = "wrong device"; return false; }
  uint8_t dummy[600];
  if (receive(dummy, 20000) != 0 || !ready) return false;
  delay(SETTLE_MS);
  return true;
}

// Not every model has these. One that fails three times while the rest works is left alone until a restart.
int extra(int which, uint16_t addr, uint8_t count, uint16_t *v) {
  static uint8_t bad[9];
  if (bad[which] >= 3) return false;
  bool ok = readRegs(addr, count, v);
  if (ok) bad[which] = 0; else if (client->isConnected()) bad[which]++;
  return ok;
}

bool poll(BluettiData &d) {
  uint16_t a[3], p[8], v[1], sw[2], ch[1], md[1], lh[2], am[1];
  if (!readRegs(102, 3, a) || !readRegs(140, 8, p) || a[0] > 100) return false;
  d.soc = a[0]; d.left = a[2]; d.dcOut = p[0]; d.acOut = p[2]; d.dcIn = p[4]; d.acIn = p[6];
  d.volts = extra(0, 1314, 1, v) ? v[0] : -1;
  bool s = extra(1, 2011, 2, sw); d.ac = s ? sw[0] : -1; d.dc = s ? sw[1] : -1;
  d.charge = extra(2, 2020, 1, ch) ? ch[0] : -1;
  d.mode = extra(3, MODE_REG, 1, md) ? md[0] : -1;
  bool h = extra(4, LOW_REG, 2, lh); d.low = h ? lh[0] : -1; d.high = h ? lh[1] : -1;
  d.amps = extra(5, AMPS_REG, 1, am) && am[0] != 404 ? am[0] : -1;   // 404: this model doesn't have it
  d.amps2 = extra(6, AMPS2_REG, 1, am) && am[0] != 404 ? am[0] : -1;
  uint16_t e[4]; bool k = extra(7, 2014, 4, e); d.ecoDc = k ? e[0] : -1; d.ecoAc = k ? e[3] : -1;
  d.screen = extra(8, 2067, 1, am) && am[0] <= 8 ? am[0] : -1;
  if (!client->isConnected()) return false;
  d.rssi = client->getRssi(); d.at = millis(); d.valid = true;
  return true;
}
}  // namespace bluetti
