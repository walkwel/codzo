# Build editor/application assets once; no CDN is required at runtime.
FROM node:24-alpine AS frontend
WORKDIR /build/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 10001 walkwel

COPY codzo ./codzo
COPY problems ./problems
COPY --from=frontend /build/codzo/static/app ./codzo/static/app
# /app/data/media holds proctoring snapshots; a new named volume inherits this owner.
RUN mkdir -p /app/data/media && chown -R walkwel:walkwel /app/data

ENV CODZO_PROBLEMS_DIR=/app/problems
USER walkwel
EXPOSE 8000
CMD ["uvicorn", "codzo.api:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-keep-alive", "60", "--proxy-headers", "--forwarded-allow-ips=127.0.0.1"]
