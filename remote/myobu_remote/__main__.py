"""Run the server over Streamable HTTP:  uv run python -m myobu_remote

Streamable HTTP is MCP's remote transport: the client POSTs JSON-RPC messages to one URL
(here /mcp). Stateless mode keeps no session between requests, so any copy of the server
can answer any request; that is what makes it easy to host later.
"""

import logging
import os
from pathlib import Path

from myobu_remote.server import build_server

DEFAULT_SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"  # the repo's skills/


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s:     [myobu] %(message)s")
    skills_dir = Path(os.environ.get("MYOBU_SKILLS_DIR", DEFAULT_SKILLS_DIR))
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    print(f"Myobu MCP server on http://{host}:{port}/mcp, skills from {skills_dir}", flush=True)
    build_server(skills_dir).run(
        "streamable-http",
        host=host,
        port=port,
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
    )


if __name__ == "__main__":
    main()
