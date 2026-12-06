FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY notification_service ./notification_service

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    NOTIFICATIONS_DATA_DIR=/app/var

EXPOSE 8001
CMD exec python -m uvicorn notification_service.app.main:app --host 0.0.0.0 --port 8001 --log-level "$(printf '%s' "${LOG_LEVEL:-INFO}" | tr '[:upper:]' '[:lower:]')"
