# syntax=docker.io/docker/dockerfile:1
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATABASE_URL=sqlite:///clinic.db \
    REFLEX_ENV=prod

WORKDIR /app

# System dependencies for building Python packages
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir reflex[db]>=0.11 alembic psycopg2-binary pytest httpx

COPY . .

# Run database migrations
RUN reflex init 2>/dev/null || true

EXPOSE 3000 8000

CMD ["sh", "-c", "reflex run --env prod --backend-host 0.0.0.0 --frontend-host 0.0.0.0"]
