# Hosted Myobu MCP server (Python, remote/). Served at https://myobu.pred8ar.in/mcp.
# The Node stdio server (server.mjs) is not part of this image.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# git: mcp is pinned to a commit on GitHub (see remote/pyproject.toml)
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app/remote

# Dependencies first, so code changes don't reinstall them
COPY remote/pyproject.toml remote/uv.lock remote/.python-version ./
RUN uv sync --frozen --no-dev --no-install-project

COPY remote/myobu_remote ./myobu_remote
COPY skills /app/skills
RUN uv sync --frozen --no-dev

ENV HOST=0.0.0.0 \
    PORT=8000 \
    MYOBU_SKILLS_DIR=/app/skills

EXPOSE 8000

CMD ["python", "-m", "myobu_remote"]
