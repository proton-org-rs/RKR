/* RKR keyboard pitch firmware, protocol 2. Position is an emitted STEP count. */
#include <Arduino.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>

const uint8_t AXES = 3;
const uint8_t STEP_PIN[AXES] = {2, 5, 8};
const uint8_t DIR_PIN[AXES] = {3, 6, 9};
const uint8_t EN_PIN[AXES] = {4, 7, 10};
const uint8_t ENABLE_ACTIVE = LOW;
const long HARD_LIMIT = 20000, MAX_RATE = 1000;
const long CAL_MAX_RATE = 100, CAL_MAX_JOG = 20, CAL_MAX_TRAVEL = 2000;
const unsigned long WATCHDOG_MS = 500;

long pos[AXES], lowLimit[AXES], highLimit[AXES], magnitude[AXES], accum[AXES];
long ticks, doneTicks, calibrationTravel;
int direction[AXES], motorSign[AXES] = {1, 1, 1};
bool busy, armed, calibrating, cableZero, pitchZero, configured;
unsigned long intervalUs, nextTick, lastContact;
char input[100];
uint8_t used;
bool overflowed;

void disarm() {
  busy = armed = calibrating = false;
}

void resetReference() {
  for (uint8_t i = 0; i < AXES; i++) pos[i] = 0;
  cableZero = pitchZero = false;
}

void status() {
  Serial.print(F("STATE"));
  for (uint8_t i = 0; i < AXES; i++) {
    Serial.print(' ');
    Serial.print(pos[i]);
  }
  Serial.print(' '); Serial.print(busy ? 1 : 0);
  Serial.print(' '); Serial.print(armed ? 1 : 0);
  Serial.print(' '); Serial.print(cableZero ? 1 : 0);
  Serial.print(' '); Serial.print(pitchZero ? 1 : 0);
  Serial.print(' '); Serial.println(calibrating ? 1 : 0);
}

void error(const char *why) {
  Serial.print(F("ERR "));
  Serial.println(why);
}

void serviceMotion() {
  if ((armed || calibrating) && millis() - lastContact > WATCHDOG_MS) disarm();
  if (!busy || (int32_t)(micros() - nextTick) < 0) return;
  // Delays extend a move instead of producing a burst of catch-up pulses.
  nextTick = micros() + intervalUs;
  bool pulse[AXES] = {};
  for (uint8_t i = 0; i < AXES; i++) {
    accum[i] += magnitude[i];
    if (accum[i] >= ticks) {
      accum[i] -= ticks;
      pulse[i] = true;
      digitalWrite(STEP_PIN[i], HIGH);
      pos[i] += direction[i];
    }
  }
  delayMicroseconds(5);
  for (uint8_t i = 0; i < AXES; i++) {
    if (pulse[i]) digitalWrite(STEP_PIN[i], LOW);
  }
  if (++doneTicks >= ticks) busy = false;
}

void startMove(const long *target, long rate) {
  ticks = doneTicks = 0;
  for (uint8_t i = 0; i < AXES; i++) {
    long delta = target[i] - pos[i];
    direction[i] = delta >= 0 ? 1 : -1;
    magnitude[i] = labs(delta);
    accum[i] = 0;
    if (magnitude[i] > ticks) ticks = magnitude[i];
    if (delta) digitalWrite(DIR_PIN[i], direction[i] * motorSign[i] > 0 ? HIGH : LOW);
  }
  intervalUs = 1000000UL / (unsigned long)rate;
  nextTick = micros() + intervalUs;
  busy = ticks > 0;
  lastContact = millis();
  status();
}

void configure(const long *a) {
  if (a[9] < 1 || a[9] > CAL_MAX_TRAVEL) { error("config"); return; }
  for (uint8_t i = 0; i < AXES; i++) {
    long lo = a[3 + 2*i], hi = a[4 + 2*i];
    if ((a[i] != 1 && a[i] != -1) || lo < -HARD_LIMIT || lo >= 0 ||
        hi > HARD_LIMIT || hi <= 0) { error("config"); return; }
  }
  for (uint8_t i = 0; i < AXES; i++) {
    bool referenced = i == 2 ? pitchZero : cableZero;
    long nextPosition = pos[i] * a[i] * motorSign[i];
    if (referenced && (nextPosition < a[3 + 2*i] || nextPosition > a[4 + 2*i])) {
      error("position_outside_new_limits");
      return;
    }
  }
  // Reflect coordinates when a direction changes, keeping the physical zero.
  for (uint8_t i = 0; i < AXES; i++) {
    if (a[i] != motorSign[i]) pos[i] = -pos[i];
    motorSign[i] = a[i];
    lowLimit[i] = a[3 + 2*i];
    highLimit[i] = a[4 + 2*i];
  }
  calibrationTravel = a[9];
  configured = true;
  status();
}

void command(char *line) {
  char *word = strtok(line, " \t");
  if (!word) { error("empty"); return; }
  long a[10];
  uint8_t n = 0;
  char *part;
  while ((part = strtok(NULL, " \t")) != NULL) {
    if (n == 10) { error("arguments"); return; }
    char *end;
    errno = 0;
    long v = strtol(part, &end, 10);
    if (end == part || *end || errno == ERANGE) { error("integer"); return; }
    a[n++] = v;
  }
  if (!strcmp(word, "HELLO") && n == 0) { Serial.println(F("RKR 2")); return; }
  if (!strcmp(word, "STOP") && n == 0) { busy = false; lastContact = millis(); status(); return; }
  if (!strcmp(word, "DISARM") && n == 0) { disarm(); status(); return; }
  if (!strcmp(word, "STATE") && n == 0) { lastContact = millis(); status(); return; }
  bool idle = !armed && !calibrating && !busy;
  if (!strcmp(word, "RESET") && n == 0 && idle) { resetReference(); status(); return; }
  if (!strcmp(word, "CONFIG") && n == 10 && idle) { configure(a); return; }
  if (!strcmp(word, "ZEROC") && n == 0 && configured && idle) {
    pos[0] = pos[1] = 0; cableZero = true; status(); return;
  }
  if (!strcmp(word, "ZEROP") && n == 0 && configured && idle) {
    pos[2] = 0; pitchZero = true; status(); return;
  }
  if (!strcmp(word, "CALARM") && n == 0 && configured && idle && !pitchZero) {
    calibrating = true; lastContact = millis(); status(); return;
  }
  if (!strcmp(word, "ARM") && n == 0 && configured && idle && cableZero && pitchZero) {
    armed = true; lastContact = millis(); status(); return;
  }
  if (!strcmp(word, "CAL") && n == 2 && calibrating && !busy) {
    if (!a[0] || a[0] < -CAL_MAX_JOG || a[0] > CAL_MAX_JOG ||
        a[1] < 1 || a[1] > CAL_MAX_RATE) { error("range"); return; }
    long target[AXES] = {pos[0], pos[1], pos[2] + a[0]};
    if (labs(target[2]) > calibrationTravel && labs(target[2]) >= labs(pos[2])) {
      error("range"); return;
    }
    startMove(target, a[1]);
    return;
  }
  if (!strcmp(word, "MOVE") && n == 4 && armed && !busy) {
    for (uint8_t i = 0; i < AXES; i++) {
      if (a[i] < lowLimit[i] || a[i] > highLimit[i]) { error("range"); return; }
    }
    if (a[3] < 1 || a[3] > MAX_RATE) { error("range"); return; }
    startMove(a, a[3]);
    return;
  }
  error("command_or_state");
}

void setup() {
  for (uint8_t i = 0; i < AXES; i++) {
    pinMode(STEP_PIN[i], OUTPUT);
    digitalWrite(STEP_PIN[i], LOW);
    pinMode(DIR_PIN[i], OUTPUT);
    digitalWrite(EN_PIN[i], ENABLE_ACTIVE);
    pinMode(EN_PIN[i], OUTPUT);
  }
  // Drivers retain holding torque when motion is disarmed.
  Serial.begin(115200);
}

void loop() {
  serviceMotion();
  for (uint8_t k = 0; k < 16 && Serial.available(); k++) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      if (overflowed) error("line_too_long");
      else { input[used] = 0; command(input); }
      used = 0;
      overflowed = false;
    } else if (!overflowed) {
      if (used < sizeof(input) - 1) input[used++] = c;
      else { overflowed = true; disarm(); }
    }
    serviceMotion();
  }
}
