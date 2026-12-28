// Node: reads one Bluetti over Bluetooth and sends an encrypted summary to the hub.
// Setup over USB: KEY <id 1-250> <32 hex characters>   and   UNIT <Bluetooth address> or UNIT name:<start of its Bluetooth name>, or UNIT none
// Packet: magic, version, node, type, boot(4), counter(4), ciphertext, tag(16). The 12-byte header is
// both the nonce and authenticated data; boot is saved and goes up every start, so it never repeats.
#include "link.h"
#include "bluetti.h"
#include "ota.h"
#ifdef WITH_PANEL
#include "ecoflow.h"
#endif
#include <Preferences.h>
#include <mbedtls/gcm.h>
Preferences prefs;
// The Pi only sends a file to a node if it finds this text in it.
const char *MARK = "POWERNODE:" ARDUINO_BOARD;
uint8_t key[16], id = 0, buf[256];
uint32_t boot, ctr = 0, acked = 0, sent = 0, lastSend = 0, wait = 0, hubBoot = 0, hubCtr = 0; volatile uint32_t lastAck = 0;
float rssi = 0, snr = 0;
// While the hub sends an update to another node, readings wait for its pause. One that gets no answer is sent again, twice at most.
uint32_t holdAt = 0, holdFor = 0, retry = 0; int tries = 0; bool awaiting = false;
bool lean = false;   // started without Bluetooth, to install an update
String line, heard = "-", unit, name;
BluettiData shared; portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;

#ifdef CYCLE_TEST
constexpr bool cycleTest = true;   // connect, read once, disconnect, repeat
#else
constexpr bool cycleTest = false;
#endif

// A switch command from the hub. Each has its own number: a repeat only gets the same answer again, never a second action.
enum : uint8_t { CMD_NONE = 0, CMD_SENT = 1, CMD_DONE = 2, CMD_UNSURE = 3, CMD_NO_LINK = 10, CMD_NOT_READY = 11, CMD_TOO_OLD = 12, CMD_KEPT = 13, CMD_DIFFERS = 14 };
enum : uint8_t { OP_CIRCUIT = 1, OP_CHARGE = 2, OP_MODE = 3, OP_RANGE = 4, OP_PANEL_MODE = 5, OP_RESERVE = 6, OP_SPEED = 7, OP_AMPS = 8, OP_CHARGE_POWER = 9, OP_CHARGE_LIMIT = 10, OP_PRIORITY = 11, OP_GEN = 12, OP_GEN_MAX = 13, OP_SWITCH = 14, OP_NAME = 15 };
// OP_CHARGE: circuit is the source (1 to 3). OP_MODE: want is a Bluetti's working mode, circuit the low limit that goes with it (0 = leave it). OP_RANGE: circuit is its low limit, want the high one.
// OP_PANEL_MODE: want is 0 for backup with EPS, 2 for self-powered. OP_RESERVE: want is the percentage. OP_SPEED: want is a Bluetti's charging speed. OP_AMPS: want is its grid input current, circuit where that model keeps it: 0 AMPS_REG, 1 AMPS2_REG.
// OP_CHARGE_POWER: want is the panel's grid charging power in hundreds of watts. OP_CHARGE_LIMIT: want is the percentage it stops at.
// OP_PRIORITY: want is the circuit's group in the outage list. OP_GEN, OP_GEN_MAX: want is the generator's battery charging power or its most, in hundreds of watts.
// OP_SWITCH: circuit says which of a Bluetti's SWITCH_REGS, want is its new value.
// OP_NAME has a message of its own (type 0x8A): circuit is the one to rename, cmdText its new name.
struct Command { uint32_t id = 0; uint8_t op = 0, circuit = 0, want = 0; };
struct __attribute__((packed)) CommandMsg { uint32_t boot, id, utc; uint8_t op, circuit, want; };
Command cmd; volatile uint8_t cmdStatus = CMD_NONE; volatile bool cmdNew = false, readNow = false, live = false;
volatile uint32_t cmdTaken = 0;

// Changes a Bluetti setting, then reads it back: only what the unit itself reports counts.
void runSetting(BluettiData &d) {
  if (!cmdNew) return;
  cmdNew = false;
  if (millis() - cmdTaken > 8000) { cmdStatus = CMD_NO_LINK; return; }   // never act late
  uint16_t v[2] = {0, 0}; bool done;
  if (cmd.op == OP_MODE) {
    if (cmd.circuit) { bluetti::writeSetting(LOW_REG, cmd.circuit); delay(300); }
    bluetti::writeSetting(MODE_REG, cmd.want); delay(500);
    uint16_t low[1] = {cmd.circuit};
    if (!bluetti::readRegs(MODE_REG, 1, v) || (cmd.circuit && !bluetti::readRegs(LOW_REG, 1, low))) { cmdStatus = CMD_UNSURE; return; }
    d.mode = v[0]; if (cmd.circuit) d.low = low[0];
    done = v[0] == cmd.want && low[0] == cmd.circuit;
  } else if (cmd.op == OP_SPEED) {
    bluetti::writeSetting(SPEED_REG, cmd.want); delay(500);
    if (!bluetti::readRegs(SPEED_REG, 1, v)) { cmdStatus = CMD_UNSURE; return; }
    d.charge = v[0]; done = v[0] == cmd.want;
  } else if (cmd.op == OP_AMPS) {
    uint16_t reg = cmd.circuit ? AMPS2_REG : AMPS_REG;
    bluetti::writeSetting(reg, cmd.want); delay(500);
    if (!bluetti::readRegs(reg, 1, v)) { cmdStatus = CMD_UNSURE; return; }
    (cmd.circuit ? d.amps2 : d.amps) = v[0]; done = v[0] == cmd.want;
  } else if (cmd.op == OP_SWITCH) {
    uint16_t reg = SWITCH_REGS[cmd.circuit];
    bluetti::writeSetting(reg, cmd.want); delay(cmd.circuit < 2 ? 1500 : 500);   // an output takes a moment
    if (!bluetti::readRegs(reg, 1, v)) { cmdStatus = CMD_UNSURE; return; }
    int *at[5] = {&d.ac, &d.dc, &d.ecoAc, &d.ecoDc, &d.screen}; *at[cmd.circuit] = v[0]; done = v[0] == cmd.want;
  } else if (cmd.op == OP_RANGE) {
    int low = cmd.circuit, high = cmd.want; bool up = high > d.high;   // the low limit must never pass the high one on the way
    if (up) { bluetti::writeSetting(HIGH_REG, high); delay(300); }
    if (low != d.low) { bluetti::writeSetting(LOW_REG, low); delay(300); }
    if (high < d.high) { bluetti::writeSetting(HIGH_REG, high); delay(300); }
    delay(300);
    if (!bluetti::readRegs(LOW_REG, 2, v)) { cmdStatus = CMD_UNSURE; return; }
    d.low = v[0]; d.high = v[1]; done = v[0] == low && v[1] == high;
  } else { cmdStatus = CMD_NOT_READY; return; }
  portENTER_CRITICAL(&mux); shared.mode = d.mode; shared.charge = d.charge; shared.amps = d.amps; shared.amps2 = d.amps2; shared.low = d.low; shared.high = d.high; shared.ac = d.ac; shared.dc = d.dc; shared.ecoAc = d.ecoAc; shared.ecoDc = d.ecoDc; shared.screen = d.screen; portEXIT_CRITICAL(&mux);
  cmdStatus = done ? CMD_DONE : CMD_KEPT;
}

// Hub silent for 10 minutes while the unit is on solar: back to the grid, so it doesn't stay there unwatched.
// Only this one change, only in this direction. Tried again every minute until the unit reports it.
void runFallback(BluettiData &d) {
  static uint32_t tried = 0;
  uint32_t last = lastAck, silent = millis() - last;   // in this order: a message arriving in between must not look like a silence of 49 days
  if (cmdNew || !leaveSolar(d.mode, silent) || (tried && millis() - tried < 60000)) return;
  tried = millis();
  if (int low = gridLow(d.high)) { bluetti::writeSetting(LOW_REG, low); delay(300); }
  bluetti::writeSetting(MODE_REG, 1); delay(500);
  uint16_t v[1]; if (!bluetti::readRegs(MODE_REG, 1, v)) return;
  d.mode = v[0]; portENTER_CRITICAL(&mux); shared.mode = d.mode; portEXIT_CRITICAL(&mux);
  Serial.printf("hub silent: grid mode %s\n", v[0] == 1 ? "set" : "not confirmed");
}

// The hub can ask to see a block of the unit's settings. Reading only; nothing here can change one.
struct __attribute__((packed)) ReadMsg { uint32_t boot; uint16_t from; uint8_t count; };
struct __attribute__((packed)) ReadReply { uint16_t from; uint8_t count, ok; uint16_t v[40]; };
alignas(4) ReadReply look; volatile uint8_t lookState = 0;   // 0 free, 1 asked, 2 ready to send. Only the side whose turn it is touches look.
void runRead() {
  if (lookState != 1) return;
  look.ok = bluetti::readRegs(look.from, look.count, look.v);
  lookState = 2;
}

// Runs on its own core so slow Bluetooth never holds up the radio.
void unitTask(void *) {
  NimBLEDevice::init(""); NimBLEDevice::setMTU(517); NimBLEDevice::setPower(9);
  for (;;) {
    uint32_t t = millis();
    if (bluetti::open(unit.c_str())) {
      Serial.printf("bluetooth connected in %lu ms\n", millis() - t);
      BluettiData d; int misses = 0, good = 0; uint32_t began = millis();
      while (bluetti::client->isConnected() && misses < (good ? 3 : 1) && !(cycleTest && good)) {
        if (bluetti::poll(d)) { misses = 0; if (!good++) Serial.printf("first reading %lu ms\n", millis() - began); portENTER_CRITICAL(&mux); shared = d; portEXIT_CRITICAL(&mux); } else misses++;
        if (!cycleTest) for (int i = 0; i < 25; i++) { if (good) { runSetting(d); runRead(); runFallback(d); } delay(200); }
      }
      if (!good) Serial.println("SILENT SESSION");
      if (cmdStatus == CMD_SENT) cmdStatus = cmdNew ? CMD_NO_LINK : CMD_UNSURE;
      cmdNew = false;
      if (lookState == 1) lookState = 0;   // the hub asks again
      bluetti::stage = "lost";
    }
    Serial.printf("bluetooth: %s\n", bluetti::stage.c_str());
    if (bluetti::client->isConnected()) bluetti::client->disconnect();
    delay(cycleTest ? 1000 : 3000);
  }
}

#ifdef WITH_PANEL
PanelData panelShared; String user; bool isPanel = false; char cmdText[33] = {}; volatile bool namesNow = false;
void runCommand(const PanelData &d) {
  static uint32_t at = 0; static bool eps = false; static uint8_t list[12]; static PanelData::Info was[12], then[12]; static uint8_t asked = 0;
  if (cmdStatus != CMD_SENT) return;
  int i = cmd.circuit - 1, l = cmd.op == OP_CIRCUIT ? d.link[i] : 0;
  if (cmdNew) {
    cmdNew = false; at = millis(); eps = false;
    if (at - cmdTaken > 3000) { cmdStatus = CMD_NO_LINK; return; }   // never act late
    if (cmd.op == OP_NAME) { asked = 0; memcpy(was, d.info, sizeof was); }
    bool sent = cmd.op == OP_NAME ? ecoflow::setName(d, cmd.circuit, cmdText) : cmd.op == OP_CIRCUIT ? ecoflow::switchCircuit(cmd.circuit, l, cmd.want) : cmd.op == OP_CHARGE ? ecoflow::forceCharge(cmd.circuit, cmd.want)
              : cmd.op == OP_RESERVE ? ecoflow::setReserve(cmd.want) : cmd.op == OP_CHARGE_POWER ? ecoflow::setNumber(panel::chargePowerMessage, cmd.want)
              : cmd.op == OP_CHARGE_LIMIT ? ecoflow::setNumber(panel::chargeLimitMessage, cmd.want)
              : cmd.op == OP_GEN ? ecoflow::setNumber(panel::genMessage, cmd.want) : cmd.op == OP_GEN_MAX ? ecoflow::setNumber(panel::genMaxMessage, cmd.want)
              : cmd.op == OP_PRIORITY ? panel::newList(d, cmd.circuit, cmd.want, list) && ecoflow::setList(list, d.midLow) : ecoflow::config(cmd.want ? panel::selfPoweredMessage : panel::backupMessage);
    if (!sent) { cmdStatus = CMD_UNSURE; return; }
  }
  if (cmd.op == OP_PANEL_MODE && !cmd.want && !eps && d.mode == 0 && d.eps != 1 && millis() - at > 1500) { eps = true; ecoflow::config(panel::epsOnMessage); }
  if (cmd.op == OP_NAME) {   // judged only by a whole new entry from the panel, asked for after the change: the new name, and everything else as it was
    uint32_t t = millis() - at;
    if (!asked) { if (t > 2000) { asked = 1; memcpy(then, d.info, sizeof then); ecoflow::askAll(); } return; }
    if (asked < 5 && t > 2000 + asked * 4000u) { asked++; ecoflow::askAll(); }   // the answer sometimes stays away or comes in part: ask again at 6, 10, 14 and 18 seconds
    int pair = d.link[i]; bool fresh = true, named = !strcmp(d.name[i], cmdText), same = true;
    for (int c : {i, pair - 1}) if (c >= 0 && c < 12) { fresh &= panel::newerInfo(d.info[c], then[c]); same &= panel::sameInfo(d.info[c], was[c]); }
    if (fresh && !same) { namesNow = true; cmdStatus = CMD_DIFFERS; }
    else if (fresh && named) { namesNow = true; cmdStatus = CMD_DONE; }
    else if (t > 21000) { namesNow = true; cmdStatus = fresh ? CMD_KEPT : CMD_UNSURE; }
    return;
  }
  bool done = cmd.op == OP_CIRCUIT ? d.on[i] == cmd.want && (!l || d.on[l - 1] == cmd.want) : cmd.op == OP_CHARGE ? d.src[i].force == cmd.want + 1
            : cmd.op == OP_RESERVE ? d.reserve == cmd.want : cmd.op == OP_CHARGE_POWER ? d.chargeW == cmd.want * 100 : cmd.op == OP_CHARGE_LIMIT ? d.chargeMax == cmd.want
            : cmd.op == OP_GEN ? d.genW == cmd.want * 100 : cmd.op == OP_GEN_MAX ? d.genMax == cmd.want * 100 : cmd.op == OP_PRIORITY ? !memcmp(d.prio, list, 12) : d.mode == cmd.want && d.eps == (cmd.want ? 0 : 1);   // what the panel itself reports
  if (done && millis() - at > 300) cmdStatus = CMD_DONE;
  else if (millis() - at > (cmd.op == OP_PANEL_MODE ? 18000 : 10000)) cmdStatus = CMD_UNSURE;
}

void panelTask(void *) {
  NimBLEDevice::init(""); NimBLEDevice::setMTU(517); NimBLEDevice::setPower(9);
  static PanelData d;
  for (;;) {
    while (!ecoflow::haveTime()) { ecoflow::stage = "need time"; delay(500); }   // never give the panel a wrong clock
    if (ecoflow::open(unit.substring(8).c_str(), user)) {
      Serial.println("panel connected");
      uint32_t began = millis(); live = true;
      while (ecoflow::poll(d, 200) && millis() - max(d.at, began) < 30000) {
        portENTER_CRITICAL(&mux); panelShared = d; portEXIT_CRITICAL(&mux);
        runCommand(d);
      }
      live = false;
      if (cmdStatus == CMD_SENT) cmdStatus = cmdNew ? CMD_NO_LINK : CMD_UNSURE;
      cmdNew = false;
      ecoflow::stage = "lost";
    }
    Serial.printf("panel: %s\n", ecoflow::stage.c_str());
    bool refused = ecoflow::stage == "login refused";
    if (ecoflow::client && ecoflow::client->isConnected()) ecoflow::client->disconnect();
    delay(refused ? 300000 : 5000);
  }
}

void drawPanel(const PanelData &d, uint32_t age, bool hub) {
  if (!haveScreen) return;
  int o = millis() / 60000 % 3;
  oled.clearDisplay(); oled.setTextSize(1);
  oled.setCursor(o, o); oled.print(name.length() ? name : "Node " + String(id));
  oled.drawFastHLine(0, 11 + o, 128, SSD1306_WHITE);
  if (d.at) {
    oled.setTextSize(3); oled.setCursor(o, 17 + o); if (d.soc >= 0) oled.print(d.soc); else oled.print("?"); oled.setTextSize(1); oled.print("%");
    oled.setCursor(62 + o, 17 + o); oled.print("use " + String(d.useW, 0) + "W");
    oled.setCursor(62 + o, 30 + o); oled.print("grid " + String(d.gridW, 0) + "W");
  } else { oled.setCursor(o, 26 + o); oled.print("Panel: " + ecoflow::stage); }
  oled.setCursor(o, 44 + o);
  oled.print(!d.at ? String("") : age > 30 ? "BT LOST " + String(age) + "s ago" : "BT ok  " + String(ecoflow::client->getRssi()));
  oled.setCursor(o, 54 + o); oled.print(ota::active() ? "Updating " + String(ota::percent()) + "%" : hub ? "Hub ok " + heard : String("NO HUB"));
  oled.display();
}
#endif

size_t seal(uint8_t type, const uint8_t *msg, size_t n, uint8_t *out) {
  uint8_t h[12] = {0xB7, 1, id, type};
  ctr++;
  memcpy(h + 4, &boot, 4); memcpy(h + 8, &ctr, 4); memcpy(out, h, 12);
  mbedtls_gcm_context g; mbedtls_gcm_init(&g);
  mbedtls_gcm_setkey(&g, MBEDTLS_CIPHER_ID_AES, key, 128);
  int e = mbedtls_gcm_crypt_and_tag(&g, MBEDTLS_GCM_ENCRYPT, n, h, 12, h, 12, msg, out + 12, 16, out + 12 + n);
  mbedtls_gcm_free(&g);
  return e ? 0 : n + 28;
}

// Accepts only genuine hub messages for this node that are newer than the last one.
int open(const uint8_t *p, size_t n, uint8_t *out) {
  if (n < 28 || p[0] != 0xB7 || p[1] != 1 || p[2] != id || !(p[3] & 0x80)) return -1;
  mbedtls_gcm_context g; mbedtls_gcm_init(&g);
  mbedtls_gcm_setkey(&g, MBEDTLS_CIPHER_ID_AES, key, 128);
  int e = mbedtls_gcm_auth_decrypt(&g, n - 28, p, 12, p, 12, p + n - 16, 16, p + 12, out);
  mbedtls_gcm_free(&g);
  if (e) return -1;
  uint32_t b, c; memcpy(&b, p + 4, 4); memcpy(&c, p + 8, 4);
  if (b < hubBoot || (b == hubBoot && c <= hubCtr)) return -1;
  if (b != hubBoot) prefs.putUInt("hubboot", b);
  hubBoot = b; hubCtr = c;
  return n - 28;
}

// Name on top, battery large, both links at the bottom. Shifts a pixel or two each minute to spare the screen.
void draw_unit(const BluettiData &d, uint32_t age, bool hub) {
  if (!haveScreen) return;
  int o = millis() / 60000 % 3;
  oled.clearDisplay(); oled.setTextSize(1);
  oled.setCursor(o, o); oled.print(name.length() ? name : "Node " + String(id));
  oled.drawFastHLine(0, 11 + o, 128, SSD1306_WHITE);
  if (d.valid) {
    oled.setTextSize(3); oled.setCursor(o, 17 + o); oled.print(d.soc); oled.setTextSize(1); oled.print("%");
    oled.setCursor(68 + o, 17 + o); oled.print("in  " + String(d.acIn + d.dcIn) + "W");
    oled.setCursor(68 + o, 30 + o); oled.print("out " + String(d.acOut + d.dcOut) + "W");
  } else { oled.setCursor(o, 26 + o); oled.print(unit.length() ? "Unit: " + bluetti::stage : String("No unit set")); }
  oled.setCursor(o, 44 + o);
  oled.print(!d.valid ? "" : age > 30 ? "BT LOST " + String(age) + "s ago" : "BT ok  " + String(d.rssi));
  oled.setCursor(o, 54 + o); oled.print(ota::active() ? "Updating " + String(ota::percent()) + "%" : hub ? "Hub ok " + heard : String("NO HUB"));
  oled.display();
}

void command(const String &s) {
  if (s.startsWith("UNIT ")) {
    String m = s.substring(5); bool byName = m.startsWith("name:") && m.length() > 8;
    if (!byName) m.toLowerCase();
    if (!byName && m != "none" && m.length() != 17) { Serial.println("ERR address"); return; }
    prefs.putString("unit", m == "none" ? "" : m); Serial.println("OK unit, restarting"); Serial.flush(); ESP.restart();
  }
  int i, sp = s.indexOf(' ', 4);
  String k = s.substring(sp + 1);
  i = s.substring(4, sp).toInt();
  if (!s.startsWith("KEY ") || sp < 0 || k.length() != 32 || i < 1 || i > 250) { Serial.println("ERR command"); return; }
  for (int j = 0; j < 16; j++) {
    char h[3] = {k[2 * j], k[2 * j + 1], 0}, *end;
    key[j] = strtoul(h, &end, 16);
    if (*end) { Serial.println("ERR hex"); return; }
  }
  id = i; prefs.putBytes("key", key, 16); prefs.putUChar("id", id); prefs.putUInt("hubboot", 0); hubBoot = hubCtr = 0;
  Serial.printf("OK node %d\n", id);
}

void setup() {
  Serial.begin(115200);
  prefs.begin("power");
  boot = prefs.getUInt("boot", 0) + 1; prefs.putUInt("boot", boot);
  if (prefs.getBytes("key", key, 16) == 16) id = prefs.getUChar("id", 0);
  hubBoot = prefs.getUInt("hubboot", 0);
  ota::setup(prefs);
  screenBegin();
  int e;
  while ((e = linkBegin())) { show("Node", "Radio error " + String(e)); Serial.printf("ERR radio %d\n", e); delay(5000); }
  randomSeed(esp_random());
  unit = prefs.getString("unit", ""); name = prefs.getString("name", "");
  lean = prefs.getBool("lean", false); if (lean) { prefs.remove("lean"); bluetti::stage = "updating"; }
#ifdef WITH_PANEL
  user = prefs.getString("user", ""); isPanel = unit.startsWith("ecoflow:") && user.length();
  if (lean) {} else if (isPanel) xTaskCreatePinnedToCore(panelTask, "panel", 16384, nullptr, 1, nullptr, 0); else
#endif
  if (unit.length() && !lean) xTaskCreatePinnedToCore(unitTask, "unit", 16384, nullptr, 1, nullptr, 0);
  Serial.printf("READY node %d boot %u version %02x%02x%02x%02x%s %s\n", id, boot, ota::running[0], ota::running[1], ota::running[2],
                ota::running[3], ota::trial ? " (on trial)" : "", MARK);
  esp_task_wdt_init(30, true); enableLoopWDT();  // restarts the board if it ever hangs
}

void sendStatus() {
  uint8_t s[64]; size_t n = seal(2, s, ota::status(s), buf);
  if (n) linkSend(buf, n, 20);
}

// Update messages from the hub. Returns true when it's a good moment to slip in a reading.
bool update(uint8_t type, const uint8_t *msg, size_t n) {
  if (type == 0x83) { ota::piece(msg, n); return false; }
  if (type == 0x82) ota::begin(msg, n, boot);
  if (type == 0x85 && n == 4 && ota::state == ota::RECEIVING && !ota::missing && !memcmp(msg, ota::job.digest, 4)) {
    ota::state = ota::INSTALLING; sendStatus();
    show(name, "Installing update");
    uint8_t e = ota::unpack();
    Serial.printf("update: result %u\n", e); Serial.flush();
    if (!e) ESP.restart();
    if (e == 3 && !lean) {   // not enough memory next to Bluetooth: start once without it. The pieces stay in flash.
      ota::state = ota::FAILED; ota::detail = 9; sendStatus();
      prefs.putBool("lean", true); delay(100); ESP.restart();
    }
    ota::fail(e);
  }
  sendStatus();
  return true;
}

void sendResult() {
  uint8_t r[5]; memcpy(r, &cmd.id, 4); r[4] = cmdStatus;
  size_t n = seal(5, r, 5, buf);
  if (n) linkSend(buf, n, 20);
}

// boot and utc make sure a recorded command can't be played back later.
void takeCommand(const uint8_t *msg) {
  CommandMsg m; memcpy(&m, msg, sizeof m);
#ifdef WITH_PANEL
  const bool panel = isPanel;
#else
  const bool panel = false;
#endif
  if (m.boot != boot || !m.id || panel != (m.op == OP_CIRCUIT || m.op == OP_CHARGE || m.op == OP_PANEL_MODE || m.op == OP_RESERVE || (m.op >= OP_CHARGE_POWER && m.op <= OP_GEN_MAX))) return;
  if (m.id == cmd.id) return sendResult();
  if (!panel) {   // a Bluetti's board has no clock; the counter in open() already rejects anything recorded earlier
    if (cmdStatus == CMD_SENT || m.id < cmd.id) return;
    BluettiData d; portENTER_CRITICAL(&mux); d = shared; portEXIT_CRITICAL(&mux);
    cmd.id = m.id; cmd.op = m.op; cmd.circuit = m.circuit; cmd.want = m.want;
    if (!d.valid || millis() - d.at > 20000) cmdStatus = CMD_NO_LINK;
    else if (m.op == OP_MODE ? (m.want != 1 && m.want != 2) || d.mode < 1 || d.mode > 4 || (m.circuit && !rangeOk(m.circuit, d.high)) : m.op == OP_SPEED ? m.want > 2 || d.charge < 0 : m.op == OP_AMPS ? !ampsOk(m.want) || m.circuit > 1 || (m.circuit ? d.amps2 : d.amps) < 1 || (m.circuit ? d.amps2 : d.amps) > 20 : m.op == OP_SWITCH ? !switchOk(m.circuit, m.want) || (m.circuit == 0 ? d.ac : m.circuit == 1 ? d.dc : m.circuit == 2 ? d.ecoAc : m.circuit == 3 ? d.ecoDc : d.screen) < 0 : m.op != OP_RANGE || !rangeOk(m.circuit, m.want) || d.low < 0 || d.high <= d.low || d.high > 100) cmdStatus = CMD_NOT_READY;
    else { cmdTaken = millis(); cmdStatus = CMD_SENT; cmdNew = true; }
    return sendResult();
  }
#ifdef WITH_PANEL
  static PanelData pd; portENTER_CRITICAL(&mux); pd = panelShared; portEXIT_CRITICAL(&mux);
  if (cmdStatus == CMD_SENT) { Serial.println("command while busy"); return; }
  cmd.id = m.id; cmd.op = m.op; cmd.circuit = m.circuit; cmd.want = m.want;
  int32_t late = ecoflow::utc() - m.utc; uint8_t ignored[12];
  if (!ecoflow::haveTime() || late > 15 || late < -15) cmdStatus = CMD_TOO_OLD;
  else if (!live || !pd.at || millis() - pd.at > 20000) cmdStatus = CMD_NO_LINK;
  else if (m.op == OP_CHARGE && (m.circuit < 1 || m.circuit > 3 || m.want > 1 || (pd.src[m.circuit - 1].flags & 3) != 3 || !pd.src[m.circuit - 1].force)) cmdStatus = CMD_NOT_READY;
  else if (m.op == OP_PANEL_MODE && ((m.want != 0 && m.want != 2) || pd.mode < 0 || pd.eps < 0 || (m.want && (pd.src[0].force == 2 || pd.src[1].force == 2 || pd.src[2].force == 2)))) cmdStatus = CMD_NOT_READY;
  else if (m.op == OP_RESERVE && (m.want < 10 || m.want > 50 || !pd.reserve)) cmdStatus = CMD_NOT_READY;
  else if (m.op == OP_CHARGE_POWER && (!panel::powerOk(m.want) || pd.chargeW <= 0)) cmdStatus = CMD_NOT_READY;
  else if (m.op == OP_CHARGE_LIMIT && (!panel::limitOk(m.want) || pd.chargeMax <= 0)) cmdStatus = CMD_NOT_READY;
  else if (m.op == OP_GEN && (!panel::genOk(m.want) || pd.genW < 0)) cmdStatus = CMD_NOT_READY;
  else if (m.op == OP_GEN_MAX && (!panel::genMaxOk(m.want) || pd.genMax < 0)) cmdStatus = CMD_NOT_READY;
  else if (m.op == OP_PRIORITY && !panel::newList(pd, m.circuit, m.want, ignored)) cmdStatus = CMD_NOT_READY;
  else if (m.op == OP_CIRCUIT && (m.circuit < 1 || m.circuit > 12 || m.want > 1 || pd.on[m.circuit - 1] < 0 || !pd.name[m.circuit - 1][0] || pd.link[m.circuit - 1] > 12)) cmdStatus = CMD_NOT_READY;
  else { cmdTaken = millis(); cmdNew = true; cmdStatus = CMD_SENT; }
  Serial.printf("command %u: op %d, %d to %d, status %d\n", cmd.id, cmd.op, cmd.circuit, cmd.want, cmdStatus);
  sendResult();
#endif
}

#ifdef WITH_PANEL
// A new name for a circuit: like CommandMsg, with the text behind it.
struct __attribute__((packed)) NameMsg { uint32_t boot, id, utc; uint8_t circuit; };
void takeName(const uint8_t *msg, size_t n) {
  NameMsg m; memcpy(&m, msg, sizeof m); size_t len = n - sizeof m;
  if (!isPanel || m.boot != boot || !m.id || len < 1 || len > 30) return;
  if (m.id == cmd.id) return sendResult();
  if (cmdStatus == CMD_SENT || m.id < cmd.id) return;
  static PanelData pd; portENTER_CRITICAL(&mux); pd = panelShared; portEXIT_CRITICAL(&mux);
  char text[33] = {}; memcpy(text, msg + sizeof m, len); uint8_t ignored[128];
  cmd.id = m.id; cmd.op = OP_NAME; cmd.circuit = m.circuit; cmd.want = 0;
  int32_t late = ecoflow::utc() - m.utc;
  if (!ecoflow::haveTime() || late > 15 || late < -15) cmdStatus = CMD_TOO_OLD;
  else if (!live || !pd.at || millis() - pd.at > 20000) cmdStatus = CMD_NO_LINK;
  else if (strlen(text) != len || !panel::nameMessage(pd, m.circuit, text, ignored)) cmdStatus = CMD_NOT_READY;
  else { memcpy(cmdText, text, sizeof text); cmdTaken = millis(); cmdNew = true; cmdStatus = CMD_SENT; }
  Serial.printf("rename %u: circuit %d, status %d\n", cmd.id, cmd.circuit, cmdStatus);
  sendResult();
}
#endif

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') { line.trim(); if (line.length()) command(line); line = ""; }
    else if (line.length() < 80) line += c;
  }
  uint8_t msg[200];
  BluettiData d; portENTER_CRITICAL(&mux); d = shared; portEXIT_CRITICAL(&mux);
  uint32_t age = d.valid ? (millis() - d.at) / 1000 : 0;
  bool gap = false;  // during an update, readings only go out when the hub has stopped to listen
#ifdef BROKEN_CRASH
  if (millis() > 8000) abort();
#endif
  if (size_t n = linkReceive(buf, rssi, snr)) {
    if (n >= 28 && buf[0] == 0xB7 && buf[1] == 1 && buf[2] != id) {
      if (buf[3] == 0x83) { holdAt = millis(); holdFor = 1000; }                    // more pieces are coming
      if (buf[3] == 0x84) { holdAt = millis(); holdFor = 250 + random(450); }       // that node answers first, then there's room
    }
    int m = open(buf, n, msg);
#ifdef BROKEN_DEAF
    m = -1;
#endif
    if (m >= 0) lastAck = millis();
    if (m == sizeof(CommandMsg) && buf[3] == 0x88) takeCommand(msg);
#ifdef WITH_PANEL
    if (m > (int)sizeof(NameMsg) && buf[3] == 0x8A) takeName(msg, m);
#endif
    if (m == sizeof(ReadMsg) && buf[3] == 0x89 && lookState == 0 && d.valid && millis() - d.at < 20000) {
      ReadMsg r; memcpy(&r, msg, sizeof r);
      if (r.boot == boot && readOk(r.from, r.count)) { look.from = r.from; look.count = r.count; lookState = 1; }
    }
#ifdef WITH_PANEL
    // From the hub: which panel to read and the account ID it wants (only accepted while this board has no unit), and the time.
    if (m > 25 && m < 80 && buf[3] == 0x86 && !unit.length()) {
      msg[m] = 0; String t = (char *)msg; int sp = t.indexOf(' ');
      if (t.startsWith("ecoflow:") && sp == 25) { prefs.putString("user", t.substring(26)); prefs.putString("unit", t.substring(0, 25)); delay(100); ESP.restart(); }
    }
    if (m == 6 && buf[3] == 0x87) {
      uint32_t now; int16_t z; memcpy(&now, msg, 4); memcpy(&z, msg + 4, 2);
      ecoflow::zone = z; ecoflow::timeSet = millis(); ecoflow::timeBase = now;
    }
#endif
    if (m >= 0 && buf[3] >= 0x82 && buf[3] <= 0x85) gap = update(buf[3], msg, m);
    if (m > 0 && buf[3] == 0x81) {
      msg[m] = 0; String t = (char *)msg; int bar = t.indexOf('|');  // "<how well the hub hears us>|<our name>"
      heard = bar < 0 ? t : t.substring(0, bar);
      if (bar > 0 && t.substring(bar + 1) != name) { name = t.substring(bar + 1); prefs.putString("name", name); }
      acked++; awaiting = false;
    }
  }
  if (lookState == 2) {
    size_t n = seal(6, (uint8_t *)&look, look.ok ? 4 + 2 * look.count : 4, buf);
    lookState = 0;
    if (n) linkSend(buf, n, 20);
  }
  static uint8_t told = CMD_NONE;
  if (cmdStatus != told) { told = cmdStatus; if (told == CMD_DONE || told == CMD_UNSURE || told == CMD_KEPT || told == CMD_DIFFERS || (told == CMD_NO_LINK && cmdTaken)) { sendResult(); readNow = true; lastSend = millis(); wait = 150; } }
  if (lean && millis() > 300000 && !ota::active()) ESP.restart();
  ota::check(lastAck && millis() - lastAck < 15000);
  uint32_t since = millis() - lastSend, due = awaiting && tries < 2 ? min(wait, retry) : wait;
  bool held = millis() - holdAt < holdFor && since < wait + 10000;   // never hold for long
  if (id && since > due && !held && (gap || !ota::active())) {
    lastSend = millis(); wait = 9000 + random(2000);
    tries = awaiting ? tries + 1 : 0; awaiting = true; retry = 2000 + random(1500);
    int m; uint8_t kind = 1;
#ifdef WITH_PANEL
    static PanelData pd; static int names = 0; static uint32_t namesAt = 0;
    portENTER_CRITICAL(&mux); pd = panelShared; portEXIT_CRITICAL(&mux);
    if (isPanel && pd.at) {
      // Names rarely change, so they go out at the start and then every half hour, one part per turn.
      bool all = true; for (int i = 0; i < 12; i++) if (!pd.name[i][0]) all = false;
      static bool turn = false; turn = !turn;
      if (namesNow) { namesNow = false; names = 0; namesAt = 0; }   // a circuit was renamed
      if (turn && !readNow && all && (names || !namesAt || millis() - namesAt > 1800000)) {
        size_t k; names = panel::packNames(pd, names, msg, 165, k); m = k; kind = 4; namesAt = millis();
        wait = 3000;
      } else { m = panel::pack(pd, (millis() - pd.at) / 1000, ecoflow::client->getRssi(), ESP.getMaxAllocHeap(), msg); kind = 3; readNow = false; }
      size_t n = seal(kind, msg, m, buf);
      if (n && !linkSend(buf, n, 30)) sent++;
      Serial.printf("sent %u acked %u panel kind %d: %d%% use %.0f grid %.0f age %lu\n", sent, acked, kind, pd.soc, pd.useW, pd.gridW, (millis() - pd.at) / 1000);
      return;
    }
    if (isPanel) m = snprintf((char *)msg, 170, "{\"up\":%lu,\"st\":\"%s\"}", millis() / 1000, ecoflow::stage.c_str()); else
#endif
    if (d.valid) m = snprintf((char *)msg, 170, "{\"soc\":%d,\"left\":%d,\"ai\":%d,\"ao\":%d,\"di\":%d,\"do\":%d,\"v\":%d,\"ac\":%d,\"dc\":%d,\"ch\":%d,\"md\":%d,\"lo\":%d,\"hi\":%d,\"am\":%d,\"a3\":%d,\"x\":%d,\"bt\":%d,\"age\":%lu}",
                              d.soc, d.left, d.acIn, d.acOut, d.dcIn, d.dcOut, d.volts, d.ac, d.dc, d.charge, d.mode, d.low, d.high, d.amps, d.amps2, packExtras(d.ecoAc, d.ecoDc, d.screen), d.rssi, age);
    else m = snprintf((char *)msg, 170, "{\"up\":%lu,\"st\":\"%s\"}", millis() / 1000, unit.length() ? bluetti::stage.c_str() : "no unit");
    size_t n = seal(kind, msg, m, buf);
    if (n && !linkSend(buf, n, 30)) sent++;
    Serial.printf("sent %u acked %u %.*s\n", sent, acked, m, msg);
  }
  static uint32_t draw = 0;
  if (screenAwake() && millis() - draw > 500) {
    draw = millis();
    bool ok = lastAck && millis() - lastAck < 13000;
    if (!id) show("NEW NODE", "Needs its key"); else
#ifdef WITH_PANEL
    if (isPanel) {
      static PanelData pd; portENTER_CRITICAL(&mux); pd = panelShared; portEXIT_CRITICAL(&mux);
      drawPanel(pd, pd.at ? (millis() - pd.at) / 1000 : 0, ok);
    } else
#endif
    draw_unit(d, age, ok);
  }
}
