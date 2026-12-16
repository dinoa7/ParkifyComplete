// Firmware-in-the-loop simulator.
// Runs the unmodified carCounter.ino against simulated traffic and prints exactly
// the serial lines the Arduino would send to the Raspberry Pi, one per line.
//
//   ./firmware_sim                      # 60 virtual seconds, as fast as possible
//   ./firmware_sim --realtime --speed 4 # stream until killed, at 4x real time (demo mode)
//   ./firmware_sim --seconds 300 --seed 7 --capacity 10
//
// The traffic model decides what physically happens (a car pulls up to the entry
// sensor, a pedestrian walks past the exit sensor, ...). The firmware alone decides
// how to classify it, so the output reflects the real detection logic.
#include "sketch.h"

#include <chrono>
#include <iostream>
#include <mutex>
#include <random>
#include <thread>

int main(int argc, char** argv) {
    double seconds = 60, speed = 1;
    bool realtime = false, forever = false, seconds_given = false;
    unsigned seed = std::random_device{}();
    int capacity = 10;
    std::string nonce;  // signed firmware only: start a session with this nonce
    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        auto next = [&]() { return i + 1 < argc ? std::string(argv[++i]) : std::string(); };
        if (a == "--seconds") { seconds = std::stod(next()); seconds_given = true; }
        else if (a == "--speed") speed = std::stod(next());
        else if (a == "--seed") seed = (unsigned)std::stoul(next());
        else if (a == "--capacity") capacity = std::stoi(next());
        else if (a == "--realtime") realtime = true;
        else if (a == "--forever") forever = true;
        else if (a == "--nonce") nonce = next();
        else { std::cerr << "unknown option " << a << "\n"; return 2; }
    }
    if (realtime && !seconds_given) forever = true;  // --realtime streams until killed
    if (speed <= 0) speed = 1;

    reset_firmware();
    setup();
    Serial.on_line = [](const std::string& l) { std::cout << l << std::endl; };
    if (!nonce.empty()) Serial.feed("N," + nonce + "\n");

    // In realtime mode, lines typed or piped into stdin reach the firmware's serial
    // input, the way bytes from the Raspberry Pi would (used for the session nonce).
    std::mutex stdin_lock;
    std::string stdin_pending;
    if (realtime) {
        std::thread([&]() {
            std::string line;
            while (std::getline(std::cin, line)) {
                std::lock_guard<std::mutex> g(stdin_lock);
                stdin_pending += line + "\n";
            }
        }).detach();
    }

    std::mt19937 rng(seed);
    std::uniform_real_distribution<float> u(0, 1);

    // One active "visitor" per sensor at a time; each is a list of (until_ms, cm) steps.
    struct Step { unsigned long until; float cm; };
    std::vector<Step> lane[3];
    unsigned long next_arrival[3] = {0, 1500, 2500};
    int parked = 0;

    auto schedule = [&](int sensor, unsigned long now) {
        float pick = u(rng);
        bool can_enter = parked < capacity, can_exit = parked > 0;
        float cm = 15 + 25 * u(rng);  // where the object sits in the 50 cm window
        if (pick < 0.75f && ((sensor == 1 && can_enter) || (sensor == 2 && can_exit))) {
            // a car pulls up to the gate sensor and waits about a second
            unsigned long dwell = 650 + (unsigned long)(500 * u(rng));
            lane[sensor] = {{now + dwell, cm}};
            parked += sensor == 1 ? 1 : -1;
        } else if (pick < 0.9f) {
            // a pedestrian walks through quickly
            lane[sensor] = {{now + 60 + (unsigned long)(100 * u(rng)), cm}};
        } else {
            // someone wanders toward the sensor (large distance change)
            lane[sensor] = {{now + 120, cm + 15}, {now + 400, cm - 5}};
        }
        // next arrival after this visitor plus the firmware cooldown and some idle time
        next_arrival[sensor] = lane[sensor].back().until + 1200 + (unsigned long)(4000 * u(rng));
    };

    mock::distance_fn() = [&](int id, unsigned long ms) -> float {
        if (id < 1 || id > 2) return 0.0f;
        for (auto& s : lane[id]) if (ms < s.until) return s.cm;
        return 0.0f;
    };

    auto wall_start = std::chrono::steady_clock::now();
    while (forever || millis() < (unsigned long)(seconds * 1000)) {
        unsigned long now = millis();
        for (int s = 1; s <= 2; ++s) {
            bool idle = lane[s].empty() || now >= lane[s].back().until;
            if (idle && now >= next_arrival[s]) schedule(s, now);
        }
        if (realtime) {
            std::lock_guard<std::mutex> g(stdin_lock);
            if (!stdin_pending.empty()) { Serial.feed(stdin_pending); stdin_pending.clear(); }
        }
        loop();
        if (realtime) {
            auto target = wall_start + std::chrono::microseconds(
                (long long)(mock::micros_now() / speed));
            std::this_thread::sleep_until(target);
        }
    }
    return 0;
}
