FROM ghcr.io/astral-sh/uv:0.13.9 AS uv
FROM python:3.12-slim
COPY --from=uv /uv /usr/local/bin/uv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git tini && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml uv.lock .python-version ./
COPY packages/contracts/pyproject.toml ./packages/contracts/pyproject.toml
COPY packages/analysis/pyproject.toml ./packages/analysis/pyproject.toml
COPY backend/pyproject.toml ./backend/pyproject.toml
COPY ai_services/pyproject.toml ./ai_services/pyproject.toml
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --all-packages --all-extras --no-install-workspace
COPY packages ./packages
COPY backend ./backend
COPY ai_services ./ai_services
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --all-packages --all-extras
RUN groupadd --gid 10001 henka && useradd --uid 10001 --gid 10001 --create-home henka && mkdir -p /data/artifacts /data/cache /data/github /repositories && chown -R henka:henka /data /home/henka && chmod 0700 /data/cache
ENV PATH="/app/.venv/bin:$PATH" HENKA_ARTIFACT_ROOT=/data/artifacts HENKA_REPOSITORY_ROOTS='["/repositories"]'
USER henka
EXPOSE 8000
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["henka", "serve", "--host", "0.0.0.0", "--port", "8000"]
