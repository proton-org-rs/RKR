#pragma once
#include <cstdint>
#include <sstream>
#include <string>

#define F(value) (value)
const uint8_t LOW = 0, HIGH = 1, OUTPUT = 1;
extern uint32_t simulatedUs;
extern int pinValues[32], risingEdges[32];
inline unsigned long micros() { return simulatedUs; }
inline unsigned long millis() { return simulatedUs / 1000; }
inline void delayMicroseconds(unsigned int count) { simulatedUs += count; }
inline void pinMode(uint8_t, uint8_t) {}
inline void digitalWrite(uint8_t pin, uint8_t value) {
    if (value && !pinValues[pin]) ++risingEdges[pin];
    pinValues[pin] = value;
}

struct TestSerial {
    std::string input;
    std::ostringstream output;
    void begin(unsigned long) {}
    bool available() { return !input.empty(); }
    char read() {
        char value = input.front();
        input.erase(0, 1);
        return value;
    }
    template <class T> void print(T value) { output << value; }
    template <class T> void println(T value) { output << value << '\n'; }
};
extern TestSerial Serial;
