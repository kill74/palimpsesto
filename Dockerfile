FROM python:3.12-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies (needs README/LICENSE + src for editable build)
COPY pyproject.toml README.md LICENSE ./
COPY src/ src/
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -e ".[dev]"
COPY alembic/ alembic/
COPY alembic.ini .
COPY benchmark/ benchmark/
COPY examples/ examples/
COPY tests/ tests/

# Create data directory
RUN mkdir -p /data

EXPOSE 8000

CMD ["uvicorn", "palimpsesto.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
