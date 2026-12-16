// carCounterSigned: the same car counter as ../carCounter.ino, with every message
// authenticated so the Raspberry Pi can reject forged or replayed sensor events.
//
// The detection code (readDistance and handleSensor) is identical to carCounter.ino
// apart from calling sendEvent() instead of Serial.println(). A test keeps the two in sync.
//
// Protocol, 9600 baud, one line per message:
//   Pi -> Arduino   N,<16 hex chars>            session nonce, sent when the Pi connects
//   Arduino -> Pi   Session,<nonce>             acknowledges the nonce
//   Arduino -> Pi   CarEnters,1,<seq>,<tag>     tag = first 8 bytes of
//                                               HMAC-SHA256(key, "<nonce>|<seq>|CarEnters,1")
//   Arduino -> Pi   NoSession                   an event happened before any nonce arrived
//
// Setup: copy secrets.example.h to secrets.h and paste in the key printed by
// scripts/generate_sensor_key.py. See docs/SECURITY.md for the threat model.
#define PARKIFY_SIGNED_FIRMWARE 1

#include "parkify_hmac.h"
#include "secrets.h"

//pin assignments
#define TRIG_PIN1 9
#define ECHO_PIN1 10
#define TRIG_PIN2 11
#define ECHO_PIN2 12

//tuning restraints
#define DISTANCE_THRESHOLD   50
#define HUMAN_TIME_THRESHOLD 200 //detector for human
#define CAR_TIME_THRESHOLD   500 //detector for car (if it crosses for this long its a long object)
#define COOLDOWN_MS          1000 //cooldown to not detect car over and over
#define PULSE_TIMEOUT        3000

//IDLE -> DETECTING -> COOLDOWN -> IDLE
//this lets sensors run independently
enum SensorState { IDLE, DETECTING, COOLDOWN };
struct SensorContext {
    SensorState   state;
    unsigned long startTime;
    float         initialDistance;
};

SensorContext sensors[3]; //indexes

//session state for message signing
char          sessionNonce[17] = "";  //empty until the Pi sends one
uint32_t      sequenceNumber   = 0;   //increases with every signed message
unsigned long lastNoSessionMs  = 0;

void resetSession() {
    sessionNonce[0] = '\0';
    sequenceNumber  = 0;
    lastNoSessionMs = 0;
}

//serial output to raspberry pi and pin triggers
void setup() {
    Serial.begin(9600);
    pinMode(TRIG_PIN1, OUTPUT);
    pinMode(ECHO_PIN1, INPUT);
    pinMode(TRIG_PIN2, OUTPUT);
    pinMode(ECHO_PIN2, INPUT);
}

//main loop
//each call advances both sensors one step through their state machines
void loop() {
    pollSession();
    handleSensor(1, TRIG_PIN1, ECHO_PIN1);
    handleSensor(2, TRIG_PIN2, ECHO_PIN2);
    delay(50);
}

//reads "N,<16 hex>" lines from the Pi without blocking
//anything else on the line is ignored, and over-long lines are dropped whole
void pollSession() {
    static char    line[20];
    static uint8_t len      = 0;
    static bool    overflow = false;

    while (Serial.available() > 0) {
        char ch = (char)Serial.read();
        if (ch == '\n' || ch == '\r') {
            if (!overflow && len == 18 && line[0] == 'N' && line[1] == ',') {
                bool hexOnly = true;
                for (uint8_t i = 2; i < 18; i++) {
                    char c = line[i];
                    if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) hexOnly = false;
                }
                if (hexOnly) {
                    memcpy(sessionNonce, line + 2, 16);
                    sessionNonce[16] = '\0';
                    sequenceNumber   = 0;
                    Serial.print("Session,");
                    Serial.println(sessionNonce);
                }
            }
            len      = 0;
            overflow = false;
        } else if (len < sizeof(line)) {
            line[len++] = ch;
        } else {
            overflow = true;
        }
    }
}

//signs and sends one event such as "CarEnters,1"
void sendEvent(const char *msg) {
    if (sessionNonce[0] == '\0') {
        //no session yet: tell the Pi (at most once a second) so it sends a nonce
        unsigned long now = millis();
        if (lastNoSessionMs == 0 || now - lastNoSessionMs >= 1000) {
            Serial.println("NoSession");
            lastNoSessionMs = now;
        }
        return;
    }
    char out[48];
    if (parkify_sign_message(PARKIFY_KEY, sizeof(PARKIFY_KEY), sessionNonce,
                             ++sequenceNumber, msg, out, sizeof(out)) > 0) {
        Serial.println(out);
    }
}

//distance reading
//sends pulse and returns distnace
float readDistance(int trigPin, int echoPin) {
    digitalWrite(trigPin, LOW);
    delayMicroseconds(2);
    digitalWrite(trigPin, HIGH);
    delayMicroseconds(10);
    digitalWrite(trigPin, LOW);
    long duration = pulseIn(echoPin, HIGH, PULSE_TIMEOUT);
    return duration * 0.034 / 2;
}

//large distance shift during window  -> human (erratic movement)
//object clears in < HUMAN_TIME_THRESHOLD ms -> human (fast pass)
//object stays for full CAR_TIME_THRESHOLD ms -> car
void handleSensor(int sensorID, int trigPin, int echoPin) {
    SensorContext &ctx = sensors[sensorID];
    unsigned long now = millis();
    switch (ctx.state) {
        //IDLE: waiting for an object to enter range
        case IDLE: {
            float distance = readDistance(trigPin, echoPin);
            if (distance > 0 && distance < DISTANCE_THRESHOLD) {
                ctx.state           = DETECTING;
                ctx.startTime       = now;
                ctx.initialDistance = distance;
            }
            break;
        }
        //DETECTING: object is in range — tracking elapsed time and distance shift
        case DETECTING: {
            unsigned long elapsed = now - ctx.startTime;
            float distance        = readDistance(trigPin, echoPin);

            bool objectLeft    = (distance <= 0 || distance >= DISTANCE_THRESHOLD);
            bool distanceShift = (abs(distance - ctx.initialDistance) > 10);
            bool timedOut      = (elapsed >= CAR_TIME_THRESHOLD);

            if (objectLeft || distanceShift || timedOut) {
                bool isHuman = distanceShift || (objectLeft && elapsed < HUMAN_TIME_THRESHOLD);

                char msg[20];
                if (isHuman) {
                    snprintf(msg, sizeof(msg), "Human,%d", sensorID);
                } else {
                    snprintf(msg, sizeof(msg), "%s,%d",
                             sensorID == 1 ? "CarEnters" : "CarExits", sensorID);
                }
                sendEvent(msg);

                ctx.state     = COOLDOWN;
                ctx.startTime = now;
            }
            break;
        }
        //COOLDOWN: fired recently; ignore new detections until COOLDOWN_MS has passed
        case COOLDOWN: {
            if (now - ctx.startTime >= COOLDOWN_MS) {
                ctx.state = IDLE;
            }
            break;
        }
    }
}
