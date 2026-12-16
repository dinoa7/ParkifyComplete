# Parkify API + live demo in one image.
#
#   docker compose up --build        then open http://localhost:8000
#
# Stage 1 compiles the real Arduino sketch for the host and runs its unit tests,
# so the image only builds if the firmware logic tests pass.
FROM gcc:14 AS firmware
WORKDIR /src
COPY ArduinoCode/ ArduinoCode/
RUN make -C ArduinoCode/host test firmware_sim firmware_sim_signed

# Stage 2: slim Python runtime with the Pi code, the API and the simulator binary.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PARKIFY_DB=/data/parking.db \
    PARKIFY_INGEST=firmware \
    PARKIFY_FIRMWARE_SIM=/app/ArduinoCode/host/firmware_sim
WORKDIR /app
COPY api/requirements.txt api/requirements.txt
COPY vision/requirements.txt vision/requirements.txt
COPY requirements-lock.txt requirements-lock.txt
RUN pip install --no-cache-dir -r api/requirements.txt -r vision/requirements.txt -c requirements-lock.txt
COPY ["Raspberry Pi/", "Raspberry Pi/"]
COPY api/ api/
# Camera occupancy model (inference only: detector, exported weights, sample photos)
COPY vision/__init__.py vision/detector.py vision/LICENSE-NOTICE.md vision/
COPY vision/weights/ vision/weights/
COPY vision/samples/ vision/samples/
COPY --from=firmware /src/ArduinoCode/host/firmware_sim ArduinoCode/host/firmware_sim
COPY --from=firmware /src/ArduinoCode/host/firmware_sim_signed ArduinoCode/host/firmware_sim_signed
RUN useradd --create-home parkify && mkdir /data && chown parkify /data
USER parkify
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=5s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"
CMD ["uvicorn", "app:app", "--app-dir", "api", "--host", "0.0.0.0", "--port", "8000"]
