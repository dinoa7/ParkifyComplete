import os
from flask import Flask, send_from_directory, jsonify
from parking_db import get_parking_status, get_recent_events

app = Flask(__name__)

#serve the website files from the sibling Website folder
WEBSITE_DIR = os.path.join(os.path.dirname(__file__), '..', 'Website')


@app.route('/')
def home():
    return send_from_directory(WEBSITE_DIR, 'home.html')


#returns current occupancy for all floors as json
@app.route('/api/parking-status')
def parking_status():
    status = get_parking_status()
    return jsonify(status)


#returns the most recent parking events as json
@app.route('/api/recent-events')
def recent_events():
    events = get_recent_events()
    return jsonify(events)


if __name__ == '__main__':
    app.run(debug=False)
