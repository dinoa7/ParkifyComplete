# Host (PC) build of the Arduino firmware for tests and the demo simulator.
CXX ?= g++
CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra
SKETCH := ../carCounter.ino
COMMON := arduino_mock.h sketch.h $(SKETCH)

all: test_car_counter firmware_sim

test_car_counter: test_car_counter.cpp $(COMMON)
	$(CXX) $(CXXFLAGS) -o $@ $<

firmware_sim: firmware_sim.cpp $(COMMON)
	$(CXX) $(CXXFLAGS) -o $@ $<

test: test_car_counter
	./test_car_counter

clean:
	rm -f test_car_counter firmware_sim

.PHONY: all test clean
