// SHA-256 and HMAC-SHA256 for small microcontrollers. No heap, no libraries.
// Used by carCounterSigned.ino to sign each sensor message, and compiled on a PC
// by the host tests, which check it against RFC 4231 and Python's hmac module.
//
// RAM: about 110 bytes for the hash state. The 64-entry constant table lives in
// flash (PROGMEM) on AVR boards so it does not use the Uno's 2 KB of RAM.
#pragma once

#include <stdint.h>
#include <stdio.h>
#include <string.h>

#if defined(ARDUINO)
#include <Arduino.h>
#endif
#if defined(__AVR__)
#include <avr/pgmspace.h>
#define PARKIFY_K(i) pgm_read_dword(&parkify_k256[i])
#define PARKIFY_PROGMEM PROGMEM
#else
#define PARKIFY_K(i) (parkify_k256[i])
#define PARKIFY_PROGMEM
#endif

#define PARKIFY_SHA256_LEN 32
#define PARKIFY_TAG_BYTES 8  // HMAC truncated to 64 bits (16 hex characters) per message

static const uint32_t parkify_k256[64] PARKIFY_PROGMEM = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};

struct ParkifySha256 {
    uint32_t state[8];
    uint8_t block[64];
    uint8_t used;     // bytes waiting in block
    uint32_t length;  // total message bytes (messages here are far below 4 GB)
};

static inline uint32_t parkify_rotr(uint32_t x, uint8_t n) { return (x >> n) | (x << (32 - n)); }

static void parkify_sha256_block(ParkifySha256* c) {
    // 16-word rolling schedule instead of the usual 64 words, to save 192 bytes of stack
    uint32_t w[16];
    uint32_t s[8];
    for (uint8_t i = 0; i < 8; i++) s[i] = c->state[i];
    for (uint8_t i = 0; i < 64; i++) {
        uint32_t wi;
        if (i < 16) {
            const uint8_t* p = c->block + 4 * i;
            wi = ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
        } else {
            uint32_t w15 = w[(i + 1) & 15], w2 = w[(i + 14) & 15];
            uint32_t s0 = parkify_rotr(w15, 7) ^ parkify_rotr(w15, 18) ^ (w15 >> 3);
            uint32_t s1 = parkify_rotr(w2, 17) ^ parkify_rotr(w2, 19) ^ (w2 >> 10);
            wi = w[i & 15] + s0 + w[(i + 9) & 15] + s1;
        }
        w[i & 15] = wi;
        uint32_t e = s[4], a = s[0];
        uint32_t t1 = s[7] + (parkify_rotr(e, 6) ^ parkify_rotr(e, 11) ^ parkify_rotr(e, 25)) +
                      ((e & s[5]) ^ (~e & s[6])) + PARKIFY_K(i) + wi;
        uint32_t t2 = (parkify_rotr(a, 2) ^ parkify_rotr(a, 13) ^ parkify_rotr(a, 22)) +
                      ((a & s[1]) ^ (a & s[2]) ^ (s[1] & s[2]));
        s[7] = s[6]; s[6] = s[5]; s[5] = s[4]; s[4] = s[3] + t1;
        s[3] = s[2]; s[2] = s[1]; s[1] = s[0]; s[0] = t1 + t2;
    }
    for (uint8_t i = 0; i < 8; i++) c->state[i] += s[i];
}

static void parkify_sha256_init(ParkifySha256* c) {
    static const uint32_t iv[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
                                   0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
    for (uint8_t i = 0; i < 8; i++) c->state[i] = iv[i];
    c->used = 0;
    c->length = 0;
}

static void parkify_sha256_update(ParkifySha256* c, const uint8_t* data, size_t len) {
    for (size_t i = 0; i < len; i++) {
        c->block[c->used++] = data[i];
        if (c->used == 64) { parkify_sha256_block(c); c->used = 0; }
    }
    c->length += (uint32_t)len;
}

static void parkify_sha256_final(ParkifySha256* c, uint8_t out[PARKIFY_SHA256_LEN]) {
    uint32_t bits = c->length << 3, high = c->length >> 29;
    uint8_t pad = 0x80;
    parkify_sha256_update(c, &pad, 1);
    pad = 0;
    while (c->used != 56) parkify_sha256_update(c, &pad, 1);
    uint8_t len[8] = {0, 0, 0, (uint8_t)high, (uint8_t)(bits >> 24), (uint8_t)(bits >> 16),
                      (uint8_t)(bits >> 8), (uint8_t)bits};
    parkify_sha256_update(c, len, 8);
    for (uint8_t i = 0; i < 8; i++) {
        out[4 * i] = (uint8_t)(c->state[i] >> 24);
        out[4 * i + 1] = (uint8_t)(c->state[i] >> 16);
        out[4 * i + 2] = (uint8_t)(c->state[i] >> 8);
        out[4 * i + 3] = (uint8_t)c->state[i];
    }
}

// HMAC-SHA256 (RFC 2104). Keys longer than 64 bytes are hashed first, as the RFC requires.
static void parkify_hmac_sha256(const uint8_t* key, size_t key_len, const uint8_t* msg,
                                size_t msg_len, uint8_t out[PARKIFY_SHA256_LEN]) {
    uint8_t k[64];
    uint8_t inner[PARKIFY_SHA256_LEN];
    ParkifySha256 c;
    memset(k, 0, sizeof(k));
    if (key_len > 64) {
        parkify_sha256_init(&c);
        parkify_sha256_update(&c, key, key_len);
        parkify_sha256_final(&c, k);
    } else {
        memcpy(k, key, key_len);
    }
    for (uint8_t i = 0; i < 64; i++) k[i] ^= 0x36;
    parkify_sha256_init(&c);
    parkify_sha256_update(&c, k, 64);
    parkify_sha256_update(&c, msg, msg_len);
    parkify_sha256_final(&c, inner);
    for (uint8_t i = 0; i < 64; i++) k[i] ^= 0x36 ^ 0x5c;
    parkify_sha256_init(&c);
    parkify_sha256_update(&c, k, 64);
    parkify_sha256_update(&c, inner, PARKIFY_SHA256_LEN);
    parkify_sha256_final(&c, out);
    memset(k, 0, sizeof(k));  // do not leave key material on the stack
}

// Writes "<payload>,<seq>,<16 hex tag>" into out.
// The tag covers "<nonce>|<seq>|<payload>", so a message cannot be replayed in
// another session (different nonce) or reordered inside one (seq is signed).
// Returns the length written, or 0 if out is too small.
static size_t parkify_sign_message(const uint8_t* key, size_t key_len, const char* nonce,
                                   uint32_t seq, const char* payload, char* out, size_t out_size) {
    char signed_text[96];
    int n = snprintf(signed_text, sizeof(signed_text), "%s|%lu|%s", nonce, (unsigned long)seq, payload);
    if (n <= 0 || (size_t)n >= sizeof(signed_text)) return 0;
    uint8_t mac[PARKIFY_SHA256_LEN];
    parkify_hmac_sha256(key, key_len, (const uint8_t*)signed_text, (size_t)n, mac);
    int m = snprintf(out, out_size, "%s,%lu,", payload, (unsigned long)seq);
    if (m <= 0 || (size_t)m + 2 * PARKIFY_TAG_BYTES + 1 > out_size) return 0;
    static const char hex[] = "0123456789abcdef";
    for (uint8_t i = 0; i < PARKIFY_TAG_BYTES; i++) {
        out[m++] = hex[mac[i] >> 4];
        out[m++] = hex[mac[i] & 15];
    }
    out[m] = '\0';
    return (size_t)m;
}
