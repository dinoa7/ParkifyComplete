#!/bin/bash
# Compile ArduinoCode/carCounter.ino for a classic Arduino Uno (ATmega328P) without
# the Arduino IDE, using avr-gcc and the official ArduinoCore-avr sources.
#
#   scripts/build_firmware_avr.sh            builds carCounter.ino
#   scripts/build_firmware_avr.sh signed     builds carCounterSigned.ino (uses secrets.h if
#                                            present, otherwise the placeholder key)
# This is a compile check only (it proves the sketch builds and fits in flash).
# To flash a board, keep using the Arduino IDE as before.
#
# Needs: gcc-avr avr-libc git     (Debian/Ubuntu: sudo apt install gcc-avr avr-libc)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
INO="$ROOT/ArduinoCode/carCounter.ino"
EXTRA_INC=""
OUT="${OUT:-$(mktemp -d)}"
CORE="${ARDUINO_CORE_AVR:-$OUT/ArduinoCore-avr}"

if [ ! -d "$CORE" ]; then
    git clone -q --depth 1 --branch 1.8.6 https://github.com/arduino/ArduinoCore-avr.git "$CORE"
fi

mkdir -p "$OUT/core"

if [ "${1:-}" = "signed" ]; then
    SIGNED="$ROOT/ArduinoCode/carCounterSigned"
    INO="$SIGNED/carCounterSigned.ino"
    mkdir -p "$OUT/inc"
    cp "$SIGNED/parkify_hmac.h" "$OUT/inc/"
    if [ -f "$SIGNED/secrets.h" ]; then cp "$SIGNED/secrets.h" "$OUT/inc/secrets.h"
    else cp "$SIGNED/secrets.example.h" "$OUT/inc/secrets.h"; fi
    EXTRA_INC="-I$OUT/inc"
fi
FLAGS="-mmcu=atmega328p -DF_CPU=16000000L -DARDUINO=10819 -DARDUINO_AVR_UNO -DARDUINO_ARCH_AVR \
-Os -ffunction-sections -fdata-sections -I$CORE/cores/arduino -I$CORE/variants/standard"
CXXFLAGS="-std=gnu++11 -fno-exceptions -fno-threadsafe-statics"

# The Arduino IDE adds this include and the prototypes automatically.
{
    echo '#include <Arduino.h>'
    echo 'float readDistance(int, int); void handleSensor(int, int, int);'
    echo 'void pollSession(); void sendEvent(const char *); void resetSession();'
    echo "#line 1 \"$(basename "$INO")\""
    cat "$INO"
} > "$OUT/sketch.cpp"

for f in "$CORE"/cores/arduino/*.c;   do avr-gcc $FLAGS -c "$f" -o "$OUT/core/$(basename "$f").o"; done
for f in "$CORE"/cores/arduino/*.cpp; do avr-g++ $FLAGS $CXXFLAGS -c "$f" -o "$OUT/core/$(basename "$f").o"; done
for f in "$CORE"/cores/arduino/*.S;   do avr-gcc $FLAGS -x assembler-with-cpp -c "$f" -o "$OUT/core/$(basename "$f").o"; done

avr-g++ $FLAGS $CXXFLAGS $EXTRA_INC -Wall -c "$OUT/sketch.cpp" -o "$OUT/sketch.o"
avr-gcc -mmcu=atmega328p -Os -Wl,--gc-sections -o "$OUT/firmware.elf" "$OUT/sketch.o" "$OUT"/core/*.o -lm
avr-size "$OUT/firmware.elf"   # text + data must fit in 32256 bytes of flash
echo "Built $OUT/firmware.elf"
