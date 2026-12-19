FROM python:3.12-slim AS builder
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends build-essential libpq-dev && rm -rf /var/lib/apt/lists/*
COPY requirements.txt constraints.txt ./
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

FROM python:3.12-slim AS runtime
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libpq5 curl ca-certificates ffmpeg && rm -rf /var/lib/apt/lists/*
COPY --from=builder /install /usr/local
RUN useradd --system --uid 1001 --user-group --create-home appuser \
    && install -d -o appuser -g appuser /var/lib/celerybeat
# litellm reads its own price list instead of fetching one at each start; two malloc arenas hold less memory.
ENV LITELLM_LOCAL_MODEL_COST_MAP=True MALLOC_ARENA_MAX=2 PYTHONUNBUFFERED=1
# The release it is (the release workflow passes its tag): the cloud may ask a linked copy that is too old to update.
ARG APP_VERSION=0.0.0-dev
ENV APP_VERSION=$APP_VERSION
COPY --chown=appuser:appuser . .
USER appuser
EXPOSE 5551
CMD ["python", "-m", "app.serving"]

# Contributors' image (docker-compose.dev.yml): the same, with the test tools, the code mounted over /app.
FROM runtime AS dev
USER root
RUN pip install --no-cache-dir -r requirements-dev.txt -c constraints.txt
USER appuser

# What `docker compose build` and the published image are.
FROM runtime
