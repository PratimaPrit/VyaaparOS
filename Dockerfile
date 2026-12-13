FROM node:22-bookworm-slim AS ui
WORKDIR /ui
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ .
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
COPY requirements*.txt ./
RUN pip install --no-cache-dir -r requirements-cloud.txt
COPY server/ server/
COPY --from=ui /ui/dist frontend/dist
ENV AUTH_MODE=firebase STORE=firestore
CMD ["sh","-c","exec uvicorn server.main:app --host 0.0.0.0 --port ${PORT:-8080}"]
