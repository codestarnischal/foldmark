# Foldmark public demo image (Render or any container host). SYNTHETIC fixture, simulated money,
# demo sign-in, no broker and no live trading. One process serves the web app at "/", the
# Practice API at "/v1" and the background engine. Demo data lives in /data and is lost when the
# container restarts. Local use does not need this file: see scripts/foldmark.sh.

# 1. Build the web client. An empty API URL makes it call the origin that served it.
FROM node:22-bookworm-slim AS web
WORKDIR /src/apps/mobile
COPY apps/mobile/package.json apps/mobile/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/mobile/ ./
RUN EXPO_PUBLIC_API_URL="" EXPO_OFFLINE=1 CI=1 npx expo export --platform web --output-dir dist

# 2. The engine and API, from the locked Python environment.
FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
RUN uv sync --frozen --no-dev
COPY --from=web /src/apps/mobile/dist /app/apps/mobile/dist
RUN useradd --create-home foldmark && mkdir -p /data && chown foldmark /data
USER foldmark
ENV PATH="/app/.venv/bin:$PATH" FOLDMARK_PUBLIC_DEMO=1 FOLDMARK_DATA_DIR=/data \
    FOLDMARK_WEB_DIR=/app/apps/mobile/dist
EXPOSE 8787
# --port defaults to $PORT (set by Render), else 8787.
CMD ["axiom", "serve", "--host", "0.0.0.0"]
