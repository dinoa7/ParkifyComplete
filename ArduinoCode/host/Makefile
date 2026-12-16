# Host (PC) build of the Arduino firmware for tests and the demo simulator.
CXX ?= g++
CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra
LDLIBS ?= -pthread
SKETCH := ../carCounter.ino
COMMON := arduino_mock.h sketch.h $(SKETCH)

# Signed firmware: same harness, different sketch, built with the public demo key.
SIGNED_DIR := ../carCounterSigned
SIGNED_FLAGS := -DPARKIFY_SKETCH='"$(SIGNED_DIR)/carCounterSigned.ino"' -Idemo_key -I$(SIGNED_DIR)
SIGNED_COMMON := arduino_mock.h sketch.h $(SIGNED_DIR)/carCounterSigned.ino \
                 $(SIGNED_DIR)/parkify_hmac.h demo_key/secrets.h

all: test_car_counter firmware_sim test_signed firmware_sim_signed

test_car_counter: test_car_counter.cpp $(COMMON)
	$(CXX) $(CXXFLAGS) -o $@ $< $(LDLIBS)

firmware_sim: firmware_sim.cpp $(COMMON)
	$(CXX) $(CXXFLAGS) -o $@ $< $(LDLIBS)

test_signed: test_signed.cpp $(SIGNED_COMMON)
	$(CXX) $(CXXFLAGS) $(SIGNED_FLAGS) -o $@ $< $(LDLIBS)

firmware_sim_signed: firmware_sim.cpp $(SIGNED_COMMON)
	$(CXX) $(CXXFLAGS) $(SIGNED_FLAGS) -o $@ $< $(LDLIBS)

test: test_car_counter test_signed
	./test_car_counter
	./test_signed

clean:
	rm -f test_car_counter firmware_sim test_signed firmware_sim_signed

.PHONY: all test clean
