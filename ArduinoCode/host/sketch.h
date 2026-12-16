// Pulls the real firmware into a host build.
// The Arduino IDE generates function prototypes automatically; a normal C++
// compiler does not, so they are declared here before the sketch is included.
#pragma once
#include "arduino_mock.h"

float readDistance(int trigPin, int echoPin);
void handleSensor(int sensorID, int trigPin, int echoPin);
void setup();
void loop();

// Which sketch to build. The Makefile overrides this for the signed firmware.
#ifndef PARKIFY_SKETCH
#define PARKIFY_SKETCH "../carCounter.ino"
#endif
void pollSession();
void sendEvent(const char* msg);

#include PARKIFY_SKETCH

// The sketch keeps its state in a global array; tests reset it between cases.
inline void reset_firmware() {
    mock::reset();
    Serial.lines.clear();
    Serial.on_line = nullptr;
    for (auto& s : sensors) s = SensorContext{IDLE, 0, 0.0f};
    Serial.partial.clear();
    Serial.input.clear();
#ifdef PARKIFY_SIGNED_FIRMWARE
    resetSession();
#endif
}

// Run loop() until the virtual clock reaches `ms`.
inline void run_until(unsigned long ms) {
    while (millis() < ms) loop();
}
