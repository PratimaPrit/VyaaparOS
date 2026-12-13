FROM node:22-bookworm-slim AS ui
WORKDIR /ui
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ .
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements*.txt ./
RUN pip install --no-cache-dir -r requirements-cloud.txt \
    && useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin app
# The whole package, so new server modules ship without Dockerfile changes.
COPY server/ server/
COPY --from=ui /ui/dist frontend/dist
ENV AUTH_MODE=firebase STORE=firestore
USER app
CMD ["sh","-c","exec uvicorn server.main:app --host 0.0.0.0 --port ${PORT:-8080}"]
