#include <stdio.h>
#include <stdlib.h>
#include "../include/bluetti_mode.h"
int main(int, char **v) { uint8_t o[8]; if (!settingMessage(atoi(v[1]), atoi(v[2]), o)) { printf("refused"); return 0; } for (uint8_t b : o) printf("%02x", b); }
