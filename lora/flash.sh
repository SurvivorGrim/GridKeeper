#!/bin/bash
# Put software on a board over USB: flash.sh <env> [port]. Keeps its key, unit and name.
# Also resets which slot starts, because an update over LoRa may have switched it.
cd "$(dirname "$0")"; B=.pio/build/$1; ET=${ESPTOOL:-"$PWD/../.tools/pio/bin/python $HOME/.platformio/packages/tool-esptoolpy/esptool.py"}
A=$(find ~/.platformio/packages/framework-arduinoespressif32/tools/partitions -name boot_app0.bin 2>/dev/null | head -1)
BL=0x0; [[ $1 == tb* ]] && BL=0x1000   # the older ESP32 on the T-Boards starts at 0x1000
exec $ET --port "${2:-/dev/ttyUSB0}" --baud "${BAUD:-921600}" write_flash $BL $B/bootloader.bin 0x8000 $B/partitions.bin 0xe000 "$A" 0x10000 $B/firmware.bin
