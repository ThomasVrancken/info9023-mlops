# Stage 1: Build dependencies
FROM python:3.14-slim AS builder
WORKDIR /app

# Install UV
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Install dependencies into a virtual environment
COPY pyproject.toml uv.lock .
RUN uv sync --frozen --no-dev --no-install-project

# Stage 2: Runtime
FROM python:3.14-slim
WORKDIR /app

# Copy virtual environment from builder
COPY --from=builder /app/.venv /app/.venv

# Copy application code
COPY . .

# Use the virtual environment
ENV PATH="/app/.venv/bin:$PATH"

CMD ["python", "./src/ml_container/train.py"]