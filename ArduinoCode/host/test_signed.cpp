// Host-side tests for the signed firmware (../carCounterSigned/carCounterSigned.ino)
// and its HMAC-SHA256 implementation (parkify_hmac.h).
// Build and run: make -C ArduinoCode/host test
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

#define TEST(name) static void name(bool& ok)
#define RUN(name)                                                              \
    do {                                                                       \
        bool ok = true;                                                        \
        name(ok);                                                              \
        if (ok) { ++passed; std::cout << "ok   " #name "\n"; }                 \
        else {                                                                 \
            ++failures;                                                        \
            std::cout << "FAIL " #name "\n  serial output:";                   \
            for (auto& l : Serial.lines) std::cout << " [" << l << "]";        \
            std::cout << "\n";                                                 \
        }                                                                      \
    } while (0)

static const char* NONCE = "0011223344556677";

static std::string hex(const uint8_t* d, size_t n) {
    static const char h[] = "0123456789abcdef";
    std::string s;
    for (size_t i = 0; i < n; i++) { s += h[d[i] >> 4]; s += h[d[i] & 15]; }
    return s;
}

static std::string hmac_hex(const std::string& key, const std::string& msg) {
    uint8_t out[32];
    parkify_hmac_sha256((const uint8_t*)key.data(), key.size(), (const uint8_t*)msg.data(),
                        msg.size(), out);
    return hex(out, 32);
}

// What the Pi should compute for a given nonce, sequence number and payload.
static std::string expected_line(const char* nonce, unsigned long seq, const std::string& payload) {
    std::string text = std::string(nonce) + "|" + std::to_string(seq) + "|" + payload;
    std::string key((const char*)PARKIFY_KEY, sizeof(PARKIFY_KEY));
    return payload + "," + std::to_string(seq) + "," + hmac_hex(key, text).substr(0, 16);
}

struct Presence { int sensor; unsigned long from_ms, to_ms; float cm; };

static void start(std::vector<Presence> items, const std::string& serial_in = "") {
    reset_firmware();
    setup();
    Serial.feed(serial_in);
    mock::distance_fn() = [items](int id, unsigned long ms) {
        for (auto& p : items)
            if (p.sensor == id && ms >= p.from_ms && ms < p.to_ms) return p.cm;
        return 0.0f;
    };
}

// ---- HMAC-SHA256 against published test vectors (RFC 4231) ----

TEST(hmac_rfc4231_case_1) {
    CHECK(hmac_hex(std::string(20, '\x0b'), "Hi There") ==
          "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7");
}

TEST(hmac_rfc4231_case_2) {
    CHECK(hmac_hex("Jefe", "what do ya want for nothing?") ==
          "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843");
}

TEST(hmac_rfc4231_case_3_binary_data) {
    CHECK(hmac_hex(std::string(20, '\xaa'), std::string(50, '\xdd')) ==
          "773ea91e36800e46854db8ebd09181a72959098b3ef8c122d9635514ced565fe");
}

TEST(hmac_rfc4231_case_6_key_longer_than_block) {
    CHECK(hmac_hex(std::string(131, '\xaa'),
                   "Test Using Larger Than Block-Size Key - Hash Key First") ==
          "60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54");
}

TEST(hmac_message_spanning_several_blocks) {
    // RFC 4231 case 7: 131-byte key and a 152-byte message
    CHECK(hmac_hex(std::string(131, '\xaa'),
                   "This is a test using a larger than block-size key and a larger than "
                   "block-size data. The key needs to be hashed before being used by the "
                   "HMAC algorithm.") ==
          "9b09ffa71b942fcb27635fbcd5b0e944bfdc63644f0713938a7f51535c3a35e2");
}

TEST(sign_message_rejects_small_buffer) {
    char tiny[16];
    CHECK(parkify_sign_message(PARKIFY_KEY, sizeof(PARKIFY_KEY), NONCE, 1, "CarEnters,1", tiny,
                               sizeof(tiny)) == 0);
}

// ---- session handling ----

TEST(no_events_are_sent_without_a_session) {
    start({{1, 1000, 1800, 30}});
    run_until(4000);
    CHECK(Serial.lines.size() == 1);
    CHECK(!Serial.lines.empty() && Serial.lines[0] == "NoSession");
}

TEST(no_session_notice_is_rate_limited) {
    // Events on both sensors within one second produce a single notice.
    start({{1, 1000, 1100, 30}, {2, 1000, 1100, 30}});
    run_until(1900);
    CHECK(Serial.lines.size() == 1);
}

TEST(nonce_is_acknowledged) {
    start({}, std::string("N,") + NONCE + "\n");
    run_until(200);
    CHECK(Serial.lines.size() == 1);
    CHECK(!Serial.lines.empty() && Serial.lines[0] == std::string("Session,") + NONCE);
}

TEST(nonce_with_crlf_line_ending_is_accepted) {
    start({}, std::string("N,") + NONCE + "\r\n");
    run_until(200);
    CHECK(Serial.lines.size() == 1);
}

TEST(malformed_nonces_are_ignored) {
    start({}, "N,0011\n"                      // too short
              "N,00112233445566XY\n"          // not hex
              "N,0011223344556677AA\n"        // too long
              "X,0011223344556677\n"          // wrong command
              "N,00112233445566AA\n"          // upper case is not accepted
              "garbage\n\n");
    run_until(300);
    CHECK(Serial.lines.empty());
}

TEST(overlong_line_does_not_break_the_next_one) {
    start({}, std::string(500, 'A') + "\n" + "N," + NONCE + "\n");
    run_until(1500);
    CHECK(Serial.lines.size() == 1);
    CHECK(!Serial.lines.empty() && Serial.lines[0] == std::string("Session,") + NONCE);
}

// ---- signed events ----

TEST(car_event_is_signed_with_nonce_and_sequence) {
    start({{1, 1000, 1800, 30}}, std::string("N,") + NONCE + "\n");
    run_until(4000);
    CHECK(Serial.lines.size() == 2);
    CHECK(Serial.lines.size() == 2 && Serial.lines[1] == expected_line(NONCE, 1, "CarEnters,1"));
}

TEST(sequence_number_increases_per_message) {
    start({{1, 1000, 1800, 30}, {2, 3000, 3800, 30}, {1, 5000, 5100, 30}},
          std::string("N,") + NONCE + "\n");
    run_until(8000);
    CHECK(Serial.lines.size() == 4);
    CHECK(Serial.lines.size() == 4 && Serial.lines[1] == expected_line(NONCE, 1, "CarEnters,1"));
    CHECK(Serial.lines.size() == 4 && Serial.lines[2] == expected_line(NONCE, 2, "CarExits,2"));
    CHECK(Serial.lines.size() == 4 && Serial.lines[3] == expected_line(NONCE, 3, "Human,1"));
}

TEST(same_event_gets_a_different_tag_each_time) {
    start({{1, 1000, 1800, 30}, {1, 4000, 4800, 30}}, std::string("N,") + NONCE + "\n");
    run_until(7000);
    CHECK(Serial.lines.size() == 3);
    CHECK(Serial.lines.size() == 3 && Serial.lines[1] != Serial.lines[2]);
}

TEST(new_nonce_restarts_sequence_and_changes_tags) {
    start({{1, 1000, 1800, 30}}, std::string("N,") + NONCE + "\n");
    run_until(3000);
    std::string first = Serial.lines.back();
    Serial.feed("N,ffeeddccbbaa9988\n");
    mock::distance_fn() = [](int id, unsigned long ms) {
        return (id == 1 && ms >= 4000 && ms < 4800) ? 30.0f : 0.0f;
    };
    run_until(7000);
    CHECK(Serial.lines.back() == expected_line("ffeeddccbbaa9988", 1, "CarEnters,1"));
    CHECK(Serial.lines.back() != first);
}

TEST(wrong_key_produces_a_different_tag) {
    char a[48], b[48];
    uint8_t other[32];
    memcpy(other, PARKIFY_KEY, 32);
    other[0] ^= 1;
    parkify_sign_message(PARKIFY_KEY, 32, NONCE, 1, "CarEnters,1", a, sizeof(a));
    parkify_sign_message(other, 32, NONCE, 1, "CarEnters,1", b, sizeof(b));
    CHECK(std::string(a) != std::string(b));
}

int main() {
    RUN(hmac_rfc4231_case_1);
    RUN(hmac_rfc4231_case_2);
    RUN(hmac_rfc4231_case_3_binary_data);
    RUN(hmac_rfc4231_case_6_key_longer_than_block);
    RUN(hmac_message_spanning_several_blocks);
    RUN(sign_message_rejects_small_buffer);
    RUN(no_events_are_sent_without_a_session);
    RUN(no_session_notice_is_rate_limited);
    RUN(nonce_is_acknowledged);
    RUN(nonce_with_crlf_line_ending_is_accepted);
    RUN(malformed_nonces_are_ignored);
    RUN(overlong_line_does_not_break_the_next_one);
    RUN(car_event_is_signed_with_nonce_and_sequence);
    RUN(sequence_number_increases_per_message);
    RUN(same_event_gets_a_different_tag_each_time);
    RUN(new_nonce_restarts_sequence_and_changes_tags);
    RUN(wrong_key_produces_a_different_tag);
    std::cout << "\n" << passed << " passed, " << failures << " failed\n";
    return failures ? 1 : 0;
}
