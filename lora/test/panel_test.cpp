// Feeds recorded panel messages (lines of "<kind> <hex>") through the board's reader and prints the hub messages.
#include <stdio.h>
#include <stdlib.h>
#include "../include/panel.h"
int main(int c, char **v) {
  if (c >= 4 && !strcmp(v[1], "name")) {   // name <circuit> <text> <settings messages in hex...>: the rename message for a panel that sent those
    PanelData d; static uint8_t b[4096]; for (int a = 4; a < c; a++) { size_t n = strlen(v[a]) / 2; for (size_t i = 0; i < n; i++) { unsigned x; sscanf(v[a] + 2 * i, "%2x", &x); b[i] = x; } panel::readPush(d, b, n); }
    uint8_t o[128]; size_t k = panel::nameMessage(d, atoi(v[2]), v[3], o); if (!k) { printf("refused"); return 0; }
    for (size_t i = 0; i < k; i++) printf("%02x", o[i]);
    PanelData::Info was = d.info[atoi(v[2]) - 1]; panel::readPush(d, o, k); const PanelData::Info &is = d.info[atoi(v[2]) - 1];
    printf(" %s %d %d", d.name[atoi(v[2]) - 1], panel::sameInfo(was, is), panel::newerInfo(is, was)); return 0;
  }
  if (c == 7) {   // <12 places> <12 links> <circuit> <group> <mid> x: the new list, then its message
    PanelData d; char *p = v[1], *l = v[2]; for (int i = 0; i < 12; i++) { d.prio[i] = strtol(p, &p, 10); d.link[i] = strtol(l, &l, 10); if (*p) p++; if (*l) l++; }
    uint8_t n[12], o[80]; if (!panel::newList(d, atoi(v[3]), atoi(v[4]), n)) { printf("refused"); return 0; }
    for (int i = 0; i < 12; i++) printf("%d%c", n[i], i < 11 ? ',' : ' '); size_t k = panel::listMessage(n, atoi(v[5]), o); for (size_t i = 0; i < k; i++) printf("%02x", o[i]); return 0;
  }
  if (c == 6) { uint8_t o[8]; size_t n = v[1][0] == 'g' ? panel::genMessage(atoi(v[2]), o) : panel::genMaxMessage(atoi(v[2]), o); for (size_t i = 0; i < n; i++) printf("%02x", o[i]); return 0; }
  if (c == 5) { uint8_t o[8]; size_t n = v[1][0] == 'p' ? panel::chargePowerMessage(atoi(v[2]), o) : panel::chargeLimitMessage(atoi(v[2]), o); for (size_t i = 0; i < n; i++) printf("%02x", o[i]); return 0; }
  if (c == 4) { uint8_t o[40]; size_t n = panel::switchMessage(atoi(v[1]), atoi(v[2]), atoi(v[3]), o); for (size_t i = 0; i < n; i++) printf("%02x", o[i]); return 0; }
  if (c == 2) { uint8_t o[8]; int k = atoi(v[1]); size_t n = k == -2 ? panel::selfPoweredMessage(o) : k == -1 ? panel::backupMessage(o) : k == -3 ? panel::epsOnMessage(o) : panel::reserveMessage(k, o); for (size_t i = 0; i < n; i++) printf("%02x", o[i]); return 0; }
  if (c == 3) { uint8_t o[8]; size_t n = panel::chargeMessage(atoi(v[1]), atoi(v[2]), o); for (size_t i = 0; i < n; i++) printf("%02x", o[i]); return 0; }
  PanelData d; static char line[8192]; static uint8_t b[4096]; int kind;
  while (scanf("%d %8191s", &kind, line) == 2) {
    size_t n = strlen(line) / 2; for (size_t i = 0; i < n; i++) { unsigned v; sscanf(line + 2 * i, "%2x", &v); b[i] = v; }
    if (kind == 1) panel::readTime(d, b, n, 5); else if (kind == 32) panel::readPush(d, b, n);
    else { uint8_t *e = (uint8_t *)malloc(n); memcpy(e, b, n); panel::readTime(d, e, n, 5); panel::readPush(d, e, n); free(e); }  // junk
  }
  uint8_t o[200]; size_t n = panel::pack(d, 2, -60, 90000, o); printf("3 "); for (size_t i = 0; i < n; i++) printf("%02x", o[i]); puts("");
  int from = 0; do { from = panel::packNames(d, from, o, 170, n); printf("4 "); for (size_t i = 0; i < n; i++) printf("%02x", o[i]); puts(""); } while (from);
}
