# syntax=docker/dockerfile:1
FROM python:3.12.4-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY pulse ./pulse
RUN pip install --no-cache-dir ".[postgres]"

COPY tracker ./tracker
COPY web/public/pulse.min.js ./web/public/pulse.min.js

RUN useradd --create-home --uid 10001 pulse
USER pulse

EXPOSE 8000
CMD ["uvicorn", "pulse.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
