# One image for both Railway services: jsi-app (web + API) and jsi-collector (cron).
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npx next build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 STATIC_DIR=/app/web/out
# FFmpeg for the studio (probe/analyze/render). Processing stays off until the owner turns it on.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app/backend
COPY backend/pyproject.toml ./
COPY backend/jsi ./jsi
RUN pip install --no-cache-dir . && useradd --create-home --uid 10001 jsi
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY backend/start.sh ./start.sh
COPY --from=web /web/out /app/web/out
RUN chmod +x start.sh
USER jsi
EXPOSE 8000
CMD ["./start.sh"]
