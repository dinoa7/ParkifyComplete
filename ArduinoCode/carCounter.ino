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
    handleSensor(1, TRIG_PIN1, ECHO_PIN1);
    handleSensor(2, TRIG_PIN2, ECHO_PIN2);
    delay(50);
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
                Serial.println(msg);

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
