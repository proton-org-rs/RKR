#include <AccelStepper.h>

const int M1_STEP = 2;
const int M1_DIR  = 3;
const int M1_ENA  = 4;
const int M2_STEP = 5;
const int M2_DIR  = 6;
const int M2_ENA  = 7;
const int M3_STEP = 8;
const int M3_DIR  = 9;
const int M3_ENA  = 10;


AccelStepper stepper1(AccelStepper::DRIVER, M1_STEP, M1_DIR);
AccelStepper stepper2(AccelStepper::DRIVER, M2_STEP, M2_DIR);
AccelStepper stepper3(AccelStepper::DRIVER, M3_STEP, M3_DIR);

static char lineBuf[80];
static uint8_t lineLen = 0;

float maxSpeed1 = 800.0f;
float maxSpeed2 = 800.0f;
float accel1 = 400.0f;
float accel2 = 400.0f;
bool useEnablePin = true;
bool enabled1 = true;
bool enabled2 = true;
// Granice kretanja trećeg motora
const long GEAR_MIN = 0;
const long GEAR_MAX = 800;  // PRIVREMENO 
const float GEAR_SPEED = 250.0f;

bool enabled3 = true;
int gearDirection = 0;

void setEnable1(bool en) {
  enabled1 = en;
  if (useEnablePin) {
    digitalWrite(M1_ENA, en ? LOW : HIGH); 
  }
}
void setEnable2(bool en) {
  enabled2 = en;
  if (useEnablePin) {
    digitalWrite(M2_ENA, en ? LOW : HIGH); 
  }
}

void setEnable3(bool en) {
  enabled3 = en;
  if (useEnablePin) {
    digitalWrite(M3_ENA, en ? LOW : HIGH);
  }
}


void setup() {
  pinMode(M1_STEP, OUTPUT); 
  pinMode(M1_DIR, OUTPUT); 
  pinMode(M1_ENA, OUTPUT);
  pinMode(M2_STEP, OUTPUT); 
  pinMode(M2_DIR, OUTPUT); 
  pinMode(M2_ENA, OUTPUT);

  pinMode(M3_STEP, OUTPUT);
  pinMode(M3_DIR, OUTPUT);
  pinMode(M3_ENA, OUTPUT);


  Serial.begin(115200);
  Serial.setTimeout(5);

  stepper1.setMaxSpeed(maxSpeed1);
  stepper1.setAcceleration(accel1);
  stepper2.setMaxSpeed(maxSpeed2);
  stepper2.setAcceleration(accel2);

  setEnable1(true);
  setEnable2(true);
  setEnable3(true);

  Serial.println(F("3x TB6600 spremno."));
  Serial.println(F("EN1/EN2/EN3, SPEED1/SPEED2,"));
  Serial.println(F("ACCEL1/ACCEL2, MOVE1/MOVE2,"));
  Serial.println(F("RUN3, STOP1/STOP2/STOP3"));

  stepper3.setMaxSpeed(GEAR_SPEED);
  stepper3.setCurrentPosition(0);

  
}

void handleLine(char *s) {
  while (*s == ' ' || *s == '\t') s++;
  if (*s == 0) return;


  if (!strncmp(s, "EN1", 3)) {
    int v;
    if (sscanf(s, "EN1 %d", &v) == 1) { setEnable1(v != 0); Serial.println(F("OK en1")); }
    else Serial.println(F("los en1"));
    return;
  }
  if (!strncmp(s, "EN2", 3)) {
    int v;
    if (sscanf(s, "EN2 %d", &v) == 1) { setEnable2(v != 0); Serial.println(F("OK en2")); }
    else Serial.println(F("los en2"));
    return;
  }

  if (!strncmp(s, "EN3", 3)) {
    int v;
    if (sscanf(s, "EN3 %d", &v) == 1) { setEnable3(v != 0);  Serial.println(F("OK en3"));} 
    else Serial.println(F("los en3"));   
    return;
  }

  if (!strncmp(s, "SPEED1", 6)) {
    int v;
        Serial.println(s);
        v = atoi(s + 7);
        Serial.println(v);
        if (sscanf(s, "SPEED1 %d", &v) == 1) {
          Serial.println(v);
          if(v>0){
              maxSpeed1 = v; stepper1.setMaxSpeed(maxSpeed1); Serial.println(F("OK speed1"));
                //Serial.println(F("!!!!!!!  %f  !!!!!!!!!!!!!!!", v));
          }
    
        } else Serial.println(F("los speed1"));
        return;
  }
  if (!strncmp(s, "SPEED2", 6)) {
    int v;
    Serial.println(s);
    v = atoi(s + 7);
    Serial.println(v);
    if (sscanf(s, "SPEED2 %d", &v) == 1) {
      Serial.println(v);
      if(v>0){
          maxSpeed2 = v; stepper2.setMaxSpeed(maxSpeed2); Serial.println(F("OK speed2"));
            //Serial.println(F("!!!!!!!  %f  !!!!!!!!!!!!!!!", v));
      }
 
    } else Serial.println(F("los speed2"));
    return;
  }

  if (!strncmp(s, "ACCEL1", 6)) {
    float v;
    if (sscanf(s, "ACCEL1 %f", &v) == 1 && v >= 0) {
      accel1 = v; stepper1.setAcceleration(accel1); Serial.println(F("OK accel1"));
    } else Serial.println(F("los accel1"));
    return;
  }
  if (!strncmp(s, "ACCEL2", 6)) {
    float v;
    if (sscanf(s, "ACCEL2 %f", &v) == 1 && v >= 0) {
      accel2 = v; stepper2.setAcceleration(accel2); Serial.println(F("OK accel2"));
    } else Serial.println(F("los accel2"));
    return;
  }

  if (!strncmp(s, "MOVE1", 5)) {
    long steps;
    if (sscanf(s, "MOVE1 %ld", &steps) == 1) {
      if (!enabled1) setEnable1(true);
      if((stepper1.currentPosition()>=1600 && steps < 0) || (stepper1.currentPosition()<=-1600 && steps > 0) || (stepper1.currentPosition()>-1600 && stepper1.currentPosition()<1600) ){
        stepper1.move(steps);
      Serial.println(F("OK MOVE1"));
      }
      else {
        stepper1.stop();
        Serial.println(F("doslo do kraja"));
      }
    } else Serial.println(F("los move1"));
    return;
  }
  if (!strncmp(s, "MOVE2", 5)) {
    long steps;
    if (sscanf(s, "MOVE2 %ld", &steps) == 1) {
      if (!enabled2) setEnable2(true);
      if((stepper2.currentPosition()>=1600 && steps < 0) || (stepper2.currentPosition()<=-1600 && steps > 0) || (stepper2.currentPosition()>-1600 && stepper2.currentPosition()<1600) ){
        stepper2.move(steps);
      Serial.println(F("OK MOVE2"));
      }
      else {
        stepper2.stop();
        Serial.println(F("doslo do kraja"));
      }
    } else Serial.println(F("los move2"));
    return;
  }

  if (!strncmp(s, "STOP1", 5)) {
    stepper1.stop();
    Serial.println(F("OK STOP1"));
    return;
  }
  if (!strncmp(s, "STOP2", 5)) {
    stepper2.stop();
    Serial.println(F("OK STOP2"));
    return;
  }

  if (!strncmp(s, "RUN3", 4)) {
    int dir;
    if (sscanf(s, "RUN3 %d", &dir) == 1 && (dir == 1 || dir == -1)) {
      
      if (!enabled3) setEnable3(true);

      long pos = stepper3.currentPosition();

      if ((dir > 0 && pos < GEAR_MAX) || (dir < 0 && pos > GEAR_MIN)) {
        gearDirection = dir;
        stepper3.setSpeed(dir * GEAR_SPEED);
        Serial.println(F("OK RUN3"));
      } else {
        gearDirection = 0;
        stepper3.setSpeed(0);
        Serial.println(F("GEAR LIMIT"));
      }

    } else {
      Serial.println(F("los run3"));
    }
    return;
  }

  if (!strncmp(s, "STOP3", 5)) {
    gearDirection = 0;
    stepper3.setSpeed(0);
    Serial.println(F("OK STOP3"));
    return;
  }

  Serial.println(F("NE postojeca komanda"));

}

void runGear() {
  long pos = stepper3.currentPosition();

  if ((gearDirection > 0 && pos >= GEAR_MAX) ||
      (gearDirection < 0 && pos <= GEAR_MIN)) {

    gearDirection = 0;
    stepper3.setSpeed(0);
    return;
  }

  stepper3.runSpeed();
}

void loop() {
  stepper1.run();
  stepper2.run();
  runGear();
  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      lineBuf[lineLen] = 0;
      handleLine(lineBuf);
      lineLen = 0;
    } else {
      if (lineLen < sizeof(lineBuf) - 1) lineBuf[lineLen++] = c;
      else { lineLen = 0; Serial.println(F("predugacka komanda")); }
    } 
  }
}
