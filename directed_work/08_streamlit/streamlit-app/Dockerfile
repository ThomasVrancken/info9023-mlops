FROM mirror.gcr.io/library/python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

COPY pyproject.toml uv.lock ./

RUN uv export --frozen --no-dev --no-hashes --no-emit-project -o /tmp/requirements.txt && \
    uv pip install --system -r /tmp/requirements.txt

COPY src/ ./src/

ENV PORT=8501

CMD ["streamlit", "run", "src/data_visualization.py", "--server.port=8501", "--server.address=0.0.0.0"]