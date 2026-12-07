#include <cassert>
#include <iostream>
#include "Arduino.h"
#include "../../firmware/rkr_controller/rkr_controller.ino"

uint32_t simulatedUs;
int pinValues[32], risingEdges[32];
TestSerial Serial;

std::string send(const std::string &line) {
    Serial.output.str("");
    Serial.input = line + "\n";
    while (Serial.available()) loop();
    return Serial.output.str();
}

void advance(unsigned int ms) {
    for (unsigned int i = 0; i < ms; ++i) {
        simulatedUs += 1000;
        loop();
    }
}

int main() {
    setup();
    assert(send("HELLO") == "RKR 2\n");
    assert(send("RESET") == "STATE 0 0 0 0 0 0 0 0\n");
    assert(send("CONFIG 1 1 1 -100 100 -100 100 -40 40 20").find("STATE") == 0);
    assert(send("ZEROC") == "STATE 0 0 0 0 0 1 0 0\n");
    assert(send("ARM") == "ERR command_or_state\n");
    assert(send("CAL 2 20") == "ERR command_or_state\n");
    assert(send("CALARM") == "STATE 0 0 0 0 0 1 0 1\n");
    assert(send("ZEROP") == "ERR command_or_state\n");
    assert(send("MOVE 8 6 4 100") == "ERR command_or_state\n");
    assert(send("CAL 21 10") == "ERR range\n");
    assert(send("CAL 5 101") == "ERR range\n");
    assert(send("CAL 20 100") == "STATE 0 0 0 1 0 1 0 1\n");
    advance(210);
    assert(send("STATE") == "STATE 0 0 20 0 0 1 0 1\n");
    assert(risingEdges[2] == 0 && risingEdges[5] == 0 && risingEdges[8] == 20);
    assert(send("CAL 1 20") == "ERR range\n");
    assert(send("CAL -20 20") == "STATE 0 0 20 1 0 1 0 1\n");
    advance(800);
    assert(send("STATE") == "STATE 0 0 10 0 0 1 0 0\n");
    assert(send("CAL -5 20") == "ERR command_or_state\n");
    assert(send("ZEROP") == "STATE 0 0 0 0 0 1 1 0\n");
    assert(send("CALARM") == "ERR command_or_state\n");
    assert(send("ARM") == "STATE 0 0 0 0 1 1 1 0\n");
    assert(send("MOVE 8 -6 4 100") == "STATE 0 0 0 1 1 1 1 0\n");
    advance(100);
    assert(send("STATE") == "STATE 8 -6 4 0 1 1 1 0\n");
    assert(risingEdges[2] == 8 && risingEdges[5] == 6 && risingEdges[8] == 34);
    assert(pinValues[3] == HIGH && pinValues[6] == LOW && pinValues[9] == HIGH);
    assert(send("MOVE 8 -6 41 100") == "ERR range\n");
    assert(send("MOVE 8 -6 4 1.2") == "ERR integer\n");
    assert(send("DISARM") == "STATE 8 -6 4 0 0 1 1 0\n");
    assert(send("CONFIG 1 1 -1 -100 100 -100 100 -3 40 20") == "ERR position_outside_new_limits\n");
    assert(send("CONFIG 1 1 -1 -100 100 -100 100 -40 40 20") == "STATE 8 -6 -4 0 0 1 1 0\n");
    assert(send("ARM") == "STATE 8 -6 -4 0 1 1 1 0\n");
    assert(send("MOVE 90 -90 20 10").find("STATE") == 0);
    assert(send(std::string(110, 'x')) == "ERR line_too_long\n");
    assert(send("STATE") == "STATE 8 -6 -4 0 0 1 1 0\n");
    assert(send("RESET") == "STATE 0 0 0 0 0 0 0 0\n");
    std::cout << "Native firmware tests passed\n";
}
