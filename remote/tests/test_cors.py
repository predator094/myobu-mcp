"""CORS for browser-based MCP hosts (e.g. the ext-apps basic-host), opt-in by origin."""

from pathlib import Path

from starlette.testclient import TestClient

from myobu_remote.__main__ import make_app
from myobu_remote.server import build_server

REPO_SKILLS = Path(__file__).resolve().parents[2] / "skills"
PREFLIGHT = {
    "Origin": "http://localhost:8080",
    "Access-Control-Request-Method": "POST",
    "Access-Control-Request-Headers": "content-type,mcp-protocol-version",
}


def test_preflight_allowed_for_listed_origin():
    app = make_app(build_server(REPO_SKILLS), cors_origins=["http://localhost:8080"])
    with TestClient(app) as client:
        res = client.options("/mcp", headers=PREFLIGHT)
    assert res.status_code == 200
    assert res.headers["access-control-allow-origin"] == "http://localhost:8080"


def test_no_cors_by_default():
    app = make_app(build_server(REPO_SKILLS), cors_origins=[])
    with TestClient(app) as client:
        res = client.options("/mcp", headers=PREFLIGHT)
    assert "access-control-allow-origin" not in res.headers


def test_cors_origins_from_env():
    from myobu_remote.__main__ import cors_origins_from_env

    assert cors_origins_from_env({}) == []
    assert cors_origins_from_env({"MYOBU_CORS_ORIGINS": " http://localhost:8080 , http://x:1 "}) == [
        "http://localhost:8080",
        "http://x:1",
    ]
