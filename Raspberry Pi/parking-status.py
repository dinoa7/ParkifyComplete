import os
from flask import Flask, send_from_directory, jsonify
from parking_db import get_parking_status, get_recent_events

app = Flask(__name__)
WEBSITE_DIR = os.path.join(os.path.dirname(__file__), '..', 'Website')


@app.route('/')
def home():
    return send_from_directory(WEBSITE_DIR, 'home.html')


@app.route('/api/parking-status')
def parking_status():
    status = get_parking_status()
    return jsonify(status)


@app.route('/api/recent-events')
def recent_events():
    events = get_recent_events()
    return jsonify(events)


if __name__ == '__main__':
    app.run(debug=False)
