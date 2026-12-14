FROM python:3.14-slim

WORKDIR /app

# Install UV
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Copy dependency files and install them
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Copy application code, model, and templates
COPY app.py model.pkl train.py ./
COPY templates/ templates/

# Add the virtual environment to PATH
ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8080

CMD ["flask", "--app", "app", "run", "--host=0.0.0.0", "--port=8080"]

