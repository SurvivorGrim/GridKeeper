#include "../include/bluetti_mode.h"
#include <cassert>
#include <cstdio>
int main() {
  assert(readOk(2207, 40) && readOk(2160, 40) && readOk(100, 1) && readOk(11960, 40) && readOk(13000, 40) && readOk(29960, 40));
  for (int from = 0; from < 65536; from++) for (int n = 0; n < 256; n++) if (readOk(from, n)) {
    assert(n >= 1 && n <= 40 && from >= 100 && from + n <= 30000);
    for (int r = from; r < from + n; r++) assert(!(r >= 2200 && r <= 2206) && !(r >= 12000 && r <= 12999));
  }
  puts("read limits pass");
}
