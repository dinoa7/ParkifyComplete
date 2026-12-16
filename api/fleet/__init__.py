"""Parkify fleet: many sensors, many garages, over MQTT.

The single-garage path (Arduino -> USB serial -> parking_db.py) is untouched.
This package is a second, independent pipeline that shows how the same events
scale to a campus: sensors publish to an MQTT broker, one ingest service keeps
the counts, and browsers get live updates over a WebSocket.
"""
