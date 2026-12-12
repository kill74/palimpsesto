# syntax=docker/dockerfile:1
# Stage graph (default target = runtime, the LAST stage):
#   builder    -> runtime dependency env (.[ratelimit] only, no dev extras)
#   devbuilder -> test dependency env (.[dev,ratelimit])
#   test       -> devbuilder env + tests/benchmark/scripts (CI only)
#   runtime    -> lean production image (no dev tooling, no test suite)
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS builder

WORKDIR /app

RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends \
    build-essential libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md LICENSE ./
COPY src/ src/
RUN pip install --no-cache-dir --upgrade pip setuptools && \
    pip install --no-cache-dir -e ".[ratelimit]"

FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS devbuilder

WORKDIR /app

RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends \
    build-essential libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md LICENSE ./
COPY src/ src/
RUN pip install --no-cache-dir --upgrade pip setuptools && \
    pip install --no-cache-dir -e ".[dev,ratelimit]"

# ---- test (CI only; never the default/production image) ----
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS test

WORKDIR /app

COPY --from=devbuilder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=devbuilder /usr/local/bin /usr/local/bin
COPY --from=devbuilder /app/src /app/src

COPY alembic/ alembic/
COPY alembic.ini .
COPY benchmark/ benchmark/
COPY scripts/ scripts/
COPY deploy/ deploy/
COPY tests/ tests/
COPY examples/ examples/
COPY README.md LICENSE pyproject.toml gates.yaml ./

CMD ["pytest", "tests/", "-q", "-m", "not integration and not llm and not live"]

# ---- runtime (default target) ----
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PALIMPSESTO_DATA_DIR=/data

WORKDIR /app

RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends \
    curl libpq5 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 app \
    && mkdir -p /data /app \
    && chown -R app:app /data /app

# Runtime dependency env (.[ratelimit] only -- no pytest/mypy/ruff) + sources.
# Migrations ship because production applies them as `migrator`; the test
# suite, benchmarks and gate scripts deliberately do not.
COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin
COPY --from=builder /app/src /app/src

COPY alembic/ alembic/
COPY alembic.ini .
COPY README.md LICENSE pyproject.toml ./

# Runtime hardening: neither should pip ship (it vendors an old
# setuptools flagged by trivy). Keep a fixed setuptools.
RUN pip install --no-cache-dir --upgrade "setuptools>=78.1.1" \
    && rm -rf /usr/local/lib/python3.12/site-packages/pip \
       /usr/local/lib/python3.12/site-packages/pip-*.dist-info \
       /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.12 \
       /root/.cache /tmp/*

RUN chown -R app:app /app

USER app

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --retries=10 CMD curl -f http://localhost:8000/health || exit 1

CMD ["uvicorn", "palimpsesto.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
