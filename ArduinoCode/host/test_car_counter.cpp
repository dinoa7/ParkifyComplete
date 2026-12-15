// Host-side tests for the car counting state machine in ../carCounter.ino.
// Build and run: make -C ArduinoCode/host test
//
// Each test scripts what the two ultrasonic sensors "see" over time, runs the
// unmodified firmware loop on a virtual clock, and checks the serial messages
// that the Raspberry Pi would receive.
#include "sketch.h"

#include <iostream>
#include <vector>

static int failures = 0, passed = 0;

#define CHECK(cond)                                                            \
    do {                                                                       \
        if (!(cond)) {                                                         \
            std::cerr << "  FAIL " << __FILE__ << ":" << __LINE__ << "  " #cond \
                      << "\n";                                                 \
            ok = false;                                                        \
        }                                                                      \
    } while (0)

struct Presence { int sensor; unsigned long from_ms, to_ms; float cm; };

// Distance profile: each Presence is an object at a fixed distance in a time window.
static mock::DistanceFn scene(std::vector<Presence> items) {
    return [items](int id, unsigned long ms) {
        for (auto& p : items)
            if (p.sensor == id && ms >= p.from_ms && ms < p.to_ms) return p.cm;
        return 0.0f;  // no echo
    };
}

static std::vector<std::string> run(mock::DistanceFn fn, unsigned long until_ms) {
    reset_firmware();
    setup();
    mock::distance_fn() = fn;
    run_until(until_ms);
    return Serial.lines;
}

static void report(const char* name, bool ok, const std::vector<std::string>& lines) {
    if (ok) { ++passed; std::cout << "ok   " << name << "\n"; return; }
    ++failures;
    std::cout << "FAIL " << name << "\n  serial output:";
    for (auto& l : lines) std::cout << " [" << l << "]";
    std::cout << "\n";
}

#define TEST(name) static void name(bool& ok)
#define RUN(name) do { bool ok = true; name(ok); report(#name, ok, Serial.lines); } while (0)

TEST(setup_opens_serial_at_9600) {
    reset_firmware();
    setup();
    CHECK(Serial.baud == 9600);
}

TEST(empty_lane_sends_nothing) {
    auto out = run(scene({}), 10000);
    CHECK(out.empty());
}

TEST(car_lingering_at_entrance_counts_as_entry) {
    // A car sits under sensor 1 at 30 cm for 0.8 s (longer than CAR_TIME_THRESHOLD).
    auto out = run(scene({{1, 1000, 1800, 30}}), 4000);
    CHECK(out.size() == 1);
    CHECK(!out.empty() && out[0] == "CarEnters,1");
}

TEST(car_at_exit_sensor_counts_as_exit) {
    auto out = run(scene({{2, 1000, 1800, 30}}), 4000);
    CHECK(out.size() == 1);
    CHECK(!out.empty() && out[0] == "CarExits,2");
}

TEST(quick_pass_is_classified_as_human) {
    // Clears in about 100 ms, under HUMAN_TIME_THRESHOLD (200 ms).
    auto out = run(scene({{1, 1000, 1100, 30}}), 4000);
    CHECK(out.size() == 1);
    CHECK(!out.empty() && out[0] == "Human,1");
}

TEST(erratic_distance_is_classified_as_human) {
    // Walks toward the sensor: 40 cm then 20 cm, a shift of more than 10 cm.
    auto out = run(scene({{1, 1000, 1150, 40}, {1, 1150, 2000, 20}}), 4000);
    CHECK(!out.empty() && out[0] == "Human,1");
}

TEST(small_wobble_still_counts_as_car) {
    // A 5 cm change stays inside the 10 cm tolerance, so it is still a car.
    auto out = run(scene({{1, 1000, 1200, 30}, {1, 1200, 2000, 35}}), 4000);
    CHECK(out.size() == 1);
    CHECK(!out.empty() && out[0] == "CarEnters,1");
}

TEST(objects_beyond_threshold_are_ignored) {
    // 55 cm is past DISTANCE_THRESHOLD (50 cm).
    auto out = run(scene({{1, 1000, 3000, 55}, {2, 1000, 3000, 55}}), 5000);
    CHECK(out.empty());
}

TEST(cooldown_suppresses_duplicate_events) {
    // Two separate short visits 0.3 s apart: the second falls inside the 1 s cooldown.
    auto out = run(scene({{1, 1000, 1100, 30}, {1, 1400, 1500, 30}}), 4000);
    CHECK(out.size() == 1);
}

TEST(events_after_cooldown_are_counted_again) {
    auto out = run(scene({{1, 1000, 1800, 30}, {1, 4000, 4800, 30}}), 7000);
    CHECK(out.size() == 2);
    CHECK(out.size() == 2 && out[0] == "CarEnters,1" && out[1] == "CarEnters,1");
}

TEST(sensors_run_independently) {
    // Overlapping activity on both sensors: each state machine reports its own event.
    auto out = run(scene({{1, 1000, 1800, 30}, {2, 1100, 1900, 25}}), 4000);
    CHECK(out.size() == 2);
    bool in = false, outEv = false;
    for (auto& l : out) { in |= (l == "CarEnters,1"); outEv |= (l == "CarExits,2"); }
    CHECK(in && outEv);
}

TEST(message_format_matches_pi_parser) {
    // The Pi splits on one comma and parses the second field as an int.
    auto out = run(scene({{1, 1000, 1800, 30}, {2, 5000, 5100, 30}}), 8000);
    CHECK(out.size() == 2);
    for (auto& l : out) {
        auto comma = l.find(',');
        CHECK(comma != std::string::npos && l.find(',', comma + 1) == std::string::npos);
        CHECK(comma != std::string::npos && std::atoi(l.c_str() + comma + 1) > 0);
    }
}

// Known limitation, pinned so any change to it is deliberate: a car that leaves
// between 200 ms and 500 ms reads as "Human", because the drop to "no echo" is
// also seen as a distance shift of more than 10 cm.
TEST(known_limitation_medium_pass_reads_as_human) {
    auto out = run(scene({{1, 1000, 1350, 30}}), 4000);
    CHECK(out.size() == 1);
    CHECK(!out.empty() && out[0] == "Human,1");
}

// Known limitation: an object that never leaves is reported again after each
// cooldown, so a car parked under the sensor would be counted more than once.
TEST(known_limitation_parked_car_retriggers) {
    auto out = run(scene({{1, 1000, 6000, 30}}), 6000);
    CHECK(out.size() >= 2);
}

int main() {
    RUN(setup_opens_serial_at_9600);
    RUN(empty_lane_sends_nothing);
    RUN(car_lingering_at_entrance_counts_as_entry);
    RUN(car_at_exit_sensor_counts_as_exit);
    RUN(quick_pass_is_classified_as_human);
    RUN(erratic_distance_is_classified_as_human);
    RUN(small_wobble_still_counts_as_car);
    RUN(objects_beyond_threshold_are_ignored);
    RUN(cooldown_suppresses_duplicate_events);
    RUN(events_after_cooldown_are_counted_again);
    RUN(sensors_run_independently);
    RUN(message_format_matches_pi_parser);
    RUN(known_limitation_medium_pass_reads_as_human);
    RUN(known_limitation_parked_car_retriggers);
    std::cout << "\n" << passed << " passed, " << failures << " failed\n";
    return failures ? 1 : 0;
}
