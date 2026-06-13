# This file is meant to be a live demo for the judges
# After multiple attempts to solve the flask and arduino connections
# They have proven to be too unreliable and fail if the raspPi
# Isn't connected to wifi.
#
# The arduino board is also quite unreliable
# with us constantly having to fix wiring issues and the sensors working
# half the time
#
# The arduino would be great for real time use when there are more stable network
# and hardware resources, but for the prototype, this code quickly allows us
# to show proof of concept

# This will allow us to prove to the judges that our sensors work
# and can transmit data. Everytime the sensor is activated, there is
# info printed out onto the commandline, and the data is stored in a CSV
# running this python script and waving hand / hotwheel in front of sensor
# will be an easy way to demonstrate proof of concept

# TLDR: Super quick miniature version of our database and car tracking hardware

# gpiozero is the necessary library to get sensor data straight from raspPi GPIO Pins
import os
from gpiozero import DigitalInputDevice
from time import sleep
from datetime import datetime

CSV_PATH = os.path.join(os.path.dirname(__file__), 'data.csv')

# getting input from pin 17
sensor = DigitalInputDevice(17)

print("Sensor Active, detecting input")

while True:
    if sensor.is_active:
        print("Car Detected\n")
        dtNow = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(CSV_PATH, "a") as logData:
            logData.write(f"Car Detected! at {dtNow}\n")
        sleep(2)
    else:
        print("No Input \n")
        sleep(2)
