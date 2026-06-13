#define TRIG_PIN1 9  // entrance sensor
#define ECHO_PIN1 10

#define TRIG_PIN2 11 // exit sensor
#define ECHO_PIN2 12

#define DISTANCE_THRESHOLD 50
#define HUMAN_TIME_THRESHOLD 200
#define CAR_TIME_THRESHOLD 500
#define COOLDOWN_MS 1000

void setup() {
    Serial.begin(9600);
    pinMode(TRIG_PIN1, OUTPUT);
    pinMode(ECHO_PIN1, INPUT);
    pinMode(TRIG_PIN2, OUTPUT);
    pinMode(ECHO_PIN2, INPUT);
}

void loop() {
    handleSensor(1, TRIG_PIN1, ECHO_PIN1);
    handleSensor(2, TRIG_PIN2, ECHO_PIN2);
    delay(50);
}

float readDistance(int trigPin, int echoPin) {
    digitalWrite(trigPin, LOW);
    delayMicroseconds(2);
    digitalWrite(trigPin, HIGH);
    delayMicroseconds(10);
    digitalWrite(trigPin, LOW);
    long duration = pulseIn(echoPin, HIGH);
    return duration * 0.034 / 2;
}

void handleSensor(int sensorID, int trigPin, int echoPin) {
    // per-sensor cooldown so both sensors remain independent
    static unsigned long lastTrigger[3] = {0, 0, 0};
    if (millis() - lastTrigger[sensorID] < COOLDOWN_MS) return;

    float distance = readDistance(trigPin, echoPin);
    if (distance <= 0 || distance >= DISTANCE_THRESHOLD) return;

    unsigned long startTime = millis();
    bool isHuman = false;

    while (millis() - startTime < CAR_TIME_THRESHOLD) {
        float newDistance = readDistance(trigPin, echoPin);

        // object left sensor range — if it cleared quickly, it's a human
        if (newDistance <= 0 || newDistance >= DISTANCE_THRESHOLD) {
            if (millis() - startTime < HUMAN_TIME_THRESHOLD) {
                isHuman = true;
            }
            break;
        }

        // large distance shift within the window also indicates a human
        if (abs(newDistance - distance) > 10) {
            isHuman = true;
            break;
        }
        delay(50);
    }

    if (isHuman) {
        Serial.print("Human,");
        Serial.println(sensorID);
    } else {
        Serial.print(sensorID == 1 ? "CarEnters," : "CarExits,");
        Serial.println(sensorID);
    }

    lastTrigger[sensorID] = millis();
}
