FROM bluenviron/mediamtx:1.21.4 AS media
FROM mirror.gcr.io/library/python:3.11-slim-bookworm

ARG CAMERA_UID=1000
ARG CAMERA_GID=1000
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends coturn \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt \
    && install -d -o "$CAMERA_UID" -g "$CAMERA_GID" /state
COPY --from=media /mediamtx /mediamtx
COPY camera_relay.py .

USER ${CAMERA_UID}:${CAMERA_GID}
CMD ["python", "camera_relay.py"]
