// Updates over LoRa. The compressed image collects in the spare data partition while the node keeps working, so a
// lost signal or power cut costs nothing: finished pieces are found again afterwards. Only a complete image that
// matches its SHA-256 gets installed, in the app slot not in use. It then has to prove itself (see trial()).
#pragma once
#include <Arduino.h>
#include <Preferences.h>
#include <esp_ota_ops.h>
#include <esp_task_wdt.h>
#include <esp_timer.h>
#if CONFIG_IDF_TARGET_ESP32S3
#include <esp32s3/rom/miniz.h>
#else
#include <esp32/rom/miniz.h>
#endif
#ifndef TRIAL_MS
#define TRIAL_MS 300000
#endif

// Tells the Arduino core not to approve a new version by itself.
extern "C" bool verifyRollbackLater() { return true; }

namespace ota {
constexpr size_t CHUNK = 168, MAX_CHUNKS = 8192;
enum State : uint8_t { IDLE, RECEIVING, INSTALLING, FAILED };
struct __attribute__((packed)) Begin { uint32_t boot, packed, raw; uint8_t digest[32]; };
struct __attribute__((packed)) Status {
  uint8_t image[4], running[4], state, detail, trial, chip;
  uint16_t base, missing; uint8_t map[32];   // which of the 256 pieces from base are here
};
Preferences *prefs;
const esp_partition_t *store = nullptr;
Begin job = {};
uint8_t running[32], have[MAX_CHUNKS / 8];
State state = IDLE; uint8_t detail = 0;
uint32_t count = 0, missing = 0, lastPiece = 0;
bool trial = false; esp_timer_handle_t trialTimer;

size_t pieceLen(uint32_t i) { return i + 1 < count ? CHUNK : job.packed - i * CHUNK; }
bool got(uint32_t i) { return have[i / 8] >> (i % 8) & 1; }
void mark(uint32_t i) { if (!got(i)) { have[i / 8] |= 1 << (i % 8); missing--; } }
bool active() { return state == RECEIVING && millis() - lastPiece < 15000; }
int percent() { return count ? 100 * (count - missing) / count : 0; }
void fail(uint8_t why) { state = FAILED; detail = why; prefs->remove("otaimg"); }

// A new version is on trial until it has run a while and reached the hub. A crash, a hang or no contact restarts
// the board during the trial, and the bootloader then goes back to the previous version.
void setup(Preferences &p) {
  prefs = &p;
  const esp_partition_t *me = esp_ota_get_running_partition();
  esp_partition_get_sha256(me, running);
  store = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_DATA_SPIFFS, nullptr);
  esp_ota_img_states_t s;
  trial = esp_ota_get_state_partition(me, &s) == ESP_OK && s == ESP_OTA_IMG_PENDING_VERIFY;
  if (trial) {
    esp_timer_create_args_t a = {}; a.callback = [](void *) { esp_restart(); }; a.name = "trial";
    if (esp_timer_create(&a, &trialTimer) || esp_timer_start_once(trialTimer, TRIAL_MS * 1000ULL)) esp_restart();
  }
}
void check(bool hubOk) {
  if (!trial || millis() < 90000 || !hubOk || esp_ota_mark_app_valid_cancel_rollback()) return;
  trial = false; esp_timer_stop(trialTimer);
  Serial.println("new version approved");
}

// myBoot changes at every start, so a recorded old update can't be played back to a node.
void begin(const uint8_t *msg, size_t n, uint32_t myBoot) {
  Begin b;
  if (n != sizeof b) return;
  memcpy(&b, msg, n);
  if (b.boot != myBoot || trial || !memcmp(b.digest, running, 32)) return;
  if (state == RECEIVING && !memcmp(b.digest, job.digest, 32)) return;
  job = b; count = (b.packed + CHUNK - 1) / CHUNK; missing = count; detail = 0; memset(have, 0, sizeof have);
  const esp_partition_t *slot = esp_ota_get_next_update_partition(nullptr);
  if (!store || !slot || !b.packed || b.packed > store->size || count > MAX_CHUNKS || b.raw > slot->size) return fail(1);
  uint8_t old[32];
  if (prefs->getBytes("otaimg", old, 32) == 32 && !memcmp(old, b.digest, 32)) {
    uint8_t piece[CHUNK];
    for (uint32_t i = 0; i < count; i++) {
      if (esp_partition_read(store, i * CHUNK, piece, pieceLen(i))) return fail(2);
      for (size_t j = 0; j < pieceLen(i); j++) if (piece[j] != 0xFF) { mark(i); break; }
    }
  } else {
    prefs->remove("otaimg");
    for (uint32_t at = 0; at < b.packed; at += 65536) {
      if (esp_partition_erase_range(store, at, min<uint32_t>(65536, store->size - at))) return fail(2);
      esp_task_wdt_reset();
    }
    prefs->putBytes("otaimg", b.digest, 32);
  }
  state = RECEIVING; lastPiece = millis();
  Serial.printf("update: %u pieces, %u missing\n", count, missing);
}

void piece(const uint8_t *msg, size_t n) {
  uint16_t i;
  if (state != RECEIVING || n < 3) return;
  memcpy(&i, msg, 2); lastPiece = millis();
  if (i >= count || n - 2 != pieceLen(i) || got(i)) return;
  if (esp_partition_write(store, i * CHUNK, msg + 2, n - 2)) return fail(2);
  mark(i);
}

// Unpacks into the spare slot, checks it, and makes it the version to start next. Returns 0 if all is well.
uint8_t unpack() {
  const esp_partition_t *slot = esp_ota_get_next_update_partition(nullptr);
  auto *z = (tinfl_decompressor *)malloc(sizeof(tinfl_decompressor));
  auto *dict = (uint8_t *)malloc(TINFL_LZ_DICT_SIZE), *in = (uint8_t *)malloc(4096);
  esp_ota_handle_t h = 0; uint8_t err = 0, digest[32];
  if (!z || !dict || !in) err = 3;
  else if (esp_ota_begin(slot, OTA_WITH_SEQUENTIAL_WRITES, &h)) err = 4;
  if (!err) {
    tinfl_init(z);
    size_t at = 0, have = 0, pos = 0, out = 0, total = 0;
    for (;;) {
      if (!have && at < job.packed) {
        have = min<size_t>(4096, job.packed - at); pos = 0;
        if (esp_partition_read(store, at, in, have)) { err = 2; break; }
        at += have; esp_task_wdt_reset();
      }
      size_t inN = have, outN = TINFL_LZ_DICT_SIZE - out;
      tinfl_status s = tinfl_decompress(z, in + pos, &inN, dict, dict + out, &outN,
                                        TINFL_FLAG_PARSE_ZLIB_HEADER | (at < job.packed ? TINFL_FLAG_HAS_MORE_INPUT : 0));
      pos += inN; have -= inN; total += outN;
      if (s < 0 || total > job.raw || (outN && esp_ota_write(h, dict + out, outN))) { err = 5; break; }
      out = (out + outN) & (TINFL_LZ_DICT_SIZE - 1);
      if (s == TINFL_STATUS_DONE) { if (total != job.raw) err = 5; break; }
      if (!inN && !outN) { err = 5; break; }
    }
    if (err) esp_ota_abort(h); else if (esp_ota_end(h)) err = 6;
  }
  free(z); free(dict); free(in);
  if (!err && (esp_partition_get_sha256(slot, digest) || memcmp(digest, job.digest, 32))) err = 7;
  if (!err && esp_ota_set_boot_partition(slot)) err = 8;
  return err;
}

size_t status(uint8_t *out) {
  Status s = {};
  memcpy(s.image, job.digest, 4); memcpy(s.running, running, 4);
  s.state = state; s.detail = detail; s.trial = trial; s.chip = CONFIG_IDF_FIRMWARE_CHIP_ID; s.missing = missing;
  if (state == RECEIVING) {
    uint32_t b = 0; while (b < count && got(b)) b++;
    s.base = b;
    for (uint32_t i = 0; i < 256; i++) if (b + i >= count || got(b + i)) s.map[i / 8] |= 1 << (i % 8);
  }
  memcpy(out, &s, sizeof s);
  return sizeof s;
}
}
