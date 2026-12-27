#include <assert.h>
#include <stdio.h>
#include "../include/bluetti_mode.h"
int main() { for (int a = -1; a < 2; a++) for (int d = -1; d < 2; d++) for (int s = -1; s < 9; s++) { int x = packExtras(a, d, s); assert(x % 3 - 1 == a && x / 3 % 3 - 1 == d && x / 9 - 1 == s && x < 100); }
  assert(packExtras(7, 404, 404) == 0 && !switchOk(0, 2) && !switchOk(4, 1) && !switchOk(5, 0) && !switchOk(-1, 0) && switchOf(2021) == -1); puts("pack tests pass"); }
