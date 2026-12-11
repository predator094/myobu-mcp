"""End to end: start the real server process and talk to it over HTTP, like a client would."""

import os
import socket
import subprocess
import sys
import time

import pytest
from mcp import Client
from mcp.client.extensions.skills import Skills as ClientSkills

PORT = 8765


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def server_process():
    env = {**os.environ, "PORT": str(PORT)}
    proc = subprocess.Popen([sys.executable, "-m", "myobu_remote"], env=env)
    try:
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                socket.create_connection(("127.0.0.1", PORT), timeout=0.5).close()
                break
            except OSError:
                time.sleep(0.2)
        else:
            pytest.fail("server did not start listening within 15 s")
        yield proc
    finally:
        proc.terminate()
        proc.wait(timeout=10)


@pytest.mark.anyio
async def test_skill_over_http(server_process):
    async with Client(f"http://127.0.0.1:{PORT}/mcp", extensions=[ClientSkills()]) as client:
        skills = await client.extension(ClientSkills).list_skills()
        assert [s.uri for s in skills] == ["skill://myobu-handoff/SKILL.md"]
        result = await client.read_resource("skill://myobu-handoff/SKILL.md")
        assert "name: myobu-handoff" in result.contents[0].text
