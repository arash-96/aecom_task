FROM python:3.13-slim

# Copy the uv binary from the official image
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

WORKDIR /app

# 1) Install dependencies first (cached unless pyproject/uv.lock change)
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

# 2) Copy the source and install the project itself.
#    alembic.ini and migrations/ are used by the "migrate" service in compose.yaml.
COPY src ./src
COPY alembic.ini ./
COPY migrations ./migrations
RUN uv sync --frozen --no-dev

# Use the venv directly, with no uv at runtime
ENV PATH="/app/.venv/bin:$PATH"

# Run as a non-root user
RUN useradd -m app && chown -R app /app
USER app

EXPOSE 8000
CMD ["fastapi", "run", "src/aecom_task/main.py", "--host", "0.0.0.0", "--port", "8000"]