# Image for the Cloud Run API. The icon cache is baked in at build time, so a
# cold start does not download 1200+ icons. Only the server and importer run here.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8080

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY cloud_server.py relic_common.py import_relics_from_screenshot.py scraper_relics.py ./
COPY outputs/relics.json outputs/relics.json
COPY outputs/relic-icon-cache/ outputs/relic-icon-cache/

# Download any icons missing from the build context, so the first recognition
# after a cold start does not have to fetch 1200+ files.
RUN python -c "import json, import_relics_from_screenshot as r; r.prefetch_icons([int(item['id']) for item in json.load(open('outputs/relics.json', encoding='utf-8'))])"

# Run as an unprivileged user; the app only needs write access to temp dirs and
# the dev-mode collection file inside /app/outputs.
RUN useradd --create-home --uid 10001 appuser \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8080') + '/api/health', timeout=3)" || exit 1

CMD ["python", "cloud_server.py"]
