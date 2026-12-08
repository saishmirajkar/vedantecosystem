# Backend API / worker / beat image.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

COPY pyproject.toml ./
COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./
RUN pip install . \
    && useradd --system --uid 10001 --home /app above \
    && mkdir -p /app/var/storage && chown -R above /app/var

USER above
EXPOSE 8000
# Migrations run on API start; worker, beat and seed override the command in docker-compose.yml.
CMD ["sh", "-c", "alembic upgrade head && python -m app.integrations.storage && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips=*"]
