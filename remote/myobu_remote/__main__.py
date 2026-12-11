"""Run the server over Streamable HTTP:  uv run python -m myobu_remote

Streamable HTTP is MCP's remote transport: the client POSTs JSON-RPC messages to one URL
(here /mcp). Stateless mode keeps no session between requests, so any copy of the server
can answer any request; that is what makes it easy to host later.

Browser-based MCP hosts (such as the ext-apps basic-host used to test the share card) call
the server from a web page, which needs CORS. It is off unless MYOBU_CORS_ORIGINS lists the
allowed origins, comma-separated, e.g. MYOBU_CORS_ORIGINS=http://localhost:8080
"""

import logging
import os
from collections.abc import Mapping
from pathlib import Path

import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp

from myobu_remote.server import build_server

DEFAULT_SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"  # the repo's skills/


def cors_origins_from_env(env: Mapping[str, str]) -> list[str]:
    return [o.strip() for o in env.get("MYOBU_CORS_ORIGINS", "").split(",") if o.strip()]


def make_app(mcp: MCPServer, cors_origins: list[str], host: str = "127.0.0.1") -> ASGIApp:
    app = mcp.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, json_response=True, host=host)
    if not cors_origins:
        return app
    return CORSMiddleware(
        app,
        allow_origins=cors_origins,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["Mcp-Session-Id"],
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s:     [myobu] %(message)s")
    skills_dir = Path(os.environ.get("MYOBU_SKILLS_DIR", DEFAULT_SKILLS_DIR))
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    origins = cors_origins_from_env(os.environ)
    print(f"Myobu MCP server on http://{host}:{port}/mcp, skills from {skills_dir}", flush=True)
    if origins:
        print(f"CORS allowed for: {', '.join(origins)}", flush=True)
    uvicorn.run(make_app(build_server(skills_dir), origins, host=host), host=host, port=port)


if __name__ == "__main__":
    main()
