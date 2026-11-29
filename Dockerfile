FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8080 \
    PUBLIC_ORIGIN=https://zamsxs-relic-backend.fly.dev \
    ALLOWED_ORIGINS=https://zamerel.github.io \
    COOKIE_SECURE=1 \
    RELIC_DB_PATH=/data/relic-users.db

WORKDIR /app

COPY relic_app_server.py import_relics_from_screenshot.py ./
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Only the normalized relic data is needed for screenshot recognition.
COPY outputs/relics.json outputs/
RUN mkdir -p /app/outputs/relic-icon-cache /data

EXPOSE 8080
CMD ["python", "relic_app_server.py"]
