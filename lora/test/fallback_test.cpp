// g++ -std=c++17 test/fallback_test.cpp -o /tmp/fallback_test && /tmp/fallback_test
#include <assert.h>
#include <initializer_list>
#include <stdio.h>
#include "../include/bluetti_mode.h"
int main() {
  assert(!leaveSolar(2, 0) && !leaveSolar(2, HUB_SILENT_MS) && leaveSolar(2, HUB_SILENT_MS + 1));
  for (int m : {-1, 0, 1, 3, 4}) assert(!leaveSolar(m, 9000000));   // other modes are never touched
  uint32_t now = 1000, heard = 0xFFFFFF00u; assert(!leaveSolar(2, now - heard));   // the clock starts over after 49 days
  assert(gridLow(-1) == 0 && gridLow(0) == 0 && gridLow(101) == 0);
  uint8_t o[8];
  for (int h = 15; h <= 100; h++) { int l = gridLow(h); assert(rangeOk(l, h) && l <= 95 && settingMessage(LOW_REG, l, o)); }
  assert(gridLow(100) == 95 && gridLow(95) == 90 && settingMessage(MODE_REG, 1, o));
  puts("fallback tests pass");
}
