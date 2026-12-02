# One image for the API (with the built web app) and the ingest worker.

FROM node:26-alpine AS web
WORKDIR /web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci
COPY apps/web ./
RUN npm run build

FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9.7 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY workers ./workers
RUN uv sync --locked --no-dev
COPY services ./services
COPY --from=web /web/dist ./web
RUN useradd --system --uid 10001 spherex && mkdir -p /data/fits && chown spherex /data/fits
USER spherex
ENV PATH=/app/.venv/bin:$PATH PYTHONPATH=/app SPHEREX_WEB_DIST=/app/web
EXPOSE 8000
CMD ["uvicorn", "--factory", "services.api.production:build_app", \
     "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
