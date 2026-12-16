// Minimal Arduino API mock so carCounter.ino can be compiled and run on a PC.
// The sketch itself is included unmodified; only the hardware calls below are faked.
//
// Time model: a virtual clock in microseconds. delay() and delayMicroseconds()
// advance it, and pulseIn() advances it by the echo length, like the real call blocks.
// Sensors: a test installs a distance function per sensor. pulseIn() turns that
// distance into an echo length with the same 0.034 cm/us constant the sketch uses,
// and returns 0 when the echo would exceed the timeout (nothing in range).
#pragma once

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <string>
#include <vector>

#define HIGH 1
#define LOW 0
#define INPUT 0
#define OUTPUT 1

namespace mock {

// distance in cm seen by sensor `id` (1 or 2) at time `ms`; return <= 0 for "no echo"
using DistanceFn = std::function<float(int id, unsigned long ms)>;

inline unsigned long long& micros_now() { static unsigned long long t = 0; return t; }
inline DistanceFn& distance_fn() {
    static DistanceFn fn = [](int, unsigned long) { return 0.0f; };
    return fn;
}
// maps echo pin -> sensor id; matches the pin assignments in carCounter.ino
inline int sensor_for_echo_pin(int pin) { return pin == 10 ? 1 : (pin == 12 ? 2 : 0); }

struct SerialPort {
    std::vector<std::string> lines;
    std::function<void(const std::string&)> on_line;  // optional live sink
    unsigned long baud = 0;
    std::string partial;  // text from print() waiting for its println()
    std::string input;    // bytes "sent by the Pi", read with available()/read()
    void begin(unsigned long b) { baud = b; }
    void print(const char* s) { partial += s; }
    void println(const char* s) {
        lines.emplace_back(partial + s);
        partial.clear();
        if (on_line) on_line(lines.back());
    }
    int available() { return (int)input.size(); }
    int read() {
        if (input.empty()) return -1;
        char c = input.front();
        input.erase(0, 1);
        return (unsigned char)c;
    }
    void feed(const std::string& text) { input += text; }  // test helper
};

inline void reset() {
    micros_now() = 0;
    distance_fn() = [](int, unsigned long) { return 0.0f; };
}

}  // namespace mock

inline mock::SerialPort Serial;

inline unsigned long millis() { return (unsigned long)(mock::micros_now() / 1000ULL); }
inline void delay(unsigned long ms) { mock::micros_now() += ms * 1000ULL; }
inline void delayMicroseconds(unsigned int us) { mock::micros_now() += us; }
inline void pinMode(int, int) {}
inline void digitalWrite(int, int) {}

inline unsigned long pulseIn(int pin, int /*state*/, unsigned long timeout_us) {
    float d = mock::distance_fn()(mock::sensor_for_echo_pin(pin), millis());
    if (d <= 0) { mock::micros_now() += timeout_us; return 0; }
    unsigned long echo = (unsigned long)std::lround(d * 2.0 / 0.034);
    if (echo > timeout_us) { mock::micros_now() += timeout_us; return 0; }
    mock::micros_now() += echo;
    return echo;
}

using std::abs;  // Arduino's abs() works on floats; std::abs gives the same result
