"""myobu_save_context / myobu_load_context against a fake Myobu backend (no network)."""

import base64
import json
import re
from pathlib import Path

import httpx2
import pytest
from mcp import Client

from myobu_remote.api import MyobuApi
from myobu_remote.bundle import CONTEXT_NAME, MANIFEST_NAME, FileProblem, clean_path, prepare_files
from myobu_remote.server import build_server

REPO_SKILLS = Path(__file__).resolve().parents[2] / "skills"
BASE = "https://myobu.test"

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


class FakeMyobu:
    """Just enough of the share API: init, upload, confirm, lookup, meta, download."""

    def __init__(self):
        self.shares: dict[str, dict] = {}  # share_id -> {passcode, files: [{file_id, name, data}]}
        self.blobs: dict[str, bytes] = {}
        self.n = 0

    def _id(self, prefix: str) -> str:
        self.n += 1
        return f"{prefix}{self.n:0{12 - len(prefix)}d}"

    def handler(self, req: httpx2.Request) -> httpx2.Response:
        path, m = req.url.path, req.method
        if m == "POST" and path == "/api/shares/init":
            body = json.loads(req.content)
            sid = self._id("S")
            files = [{"file_id": self._id("F"), "name": f["name"]} for f in body["file_metadata"]]
            self.shares[sid] = {"passcode": body["passcode"], "files": files}
            urls = [{"file_id": f["file_id"], "url": f"https://storage.test/{f['file_id']}"} for f in files]
            return httpx2.Response(200, json={"share_id": sid, "delete_token": "tok-" + sid, "upload_urls": urls})
        if m == "PUT" and req.url.host == "storage.test":
            self.blobs[path.strip("/")] = req.content
            return httpx2.Response(200)
        if m == "GET" and req.url.host == "storage.test":
            return httpx2.Response(200, content=self.blobs[path.strip("/")])
        if m == "POST" and (hit := re.fullmatch(r"/api/shares/(\w+)/confirm", path)):
            return httpx2.Response(200, json={"url": f"{BASE}/s/{hit[1]}", "expires_at": "2026-12-19T00:00:00"})
        if m == "GET" and (hit := re.fullmatch(r"/api/shares/by-passcode/(.+)", path)):
            for sid, s in self.shares.items():
                if s["passcode"] == hit[1]:
                    return httpx2.Response(200, json={"share_id": sid})
            return httpx2.Response(404, json={"detail": "not found"})
        if m == "GET" and (hit := re.fullmatch(r"/api/shares/(\w+)(/files/(\w+)/download-url)?", path)):
            share = self.shares.get(hit[1])
            if share is None:
                return httpx2.Response(404, json={"detail": "not found"})
            if req.headers.get("X-Passcode") != share["passcode"]:
                return httpx2.Response(401, json={"detail": "passcode"})
            if hit[3]:
                return httpx2.Response(200, json={"url": f"https://storage.test/{hit[3]}"})
            files = [{"file_id": f["file_id"], "name": f["name"]} for f in share["files"]]
            return httpx2.Response(200, json={"type": "files", "files": files, "expires_at": "2026-12-19T00:00:00"})
        return httpx2.Response(500, json={"detail": f"fake has no route {m} {path}"})


@pytest.fixture
def fake():
    return FakeMyobu()


def connect(fake: FakeMyobu) -> Client:
    api = MyobuApi(BASE, transport=httpx2.MockTransport(fake.handler))
    return Client(build_server(REPO_SKILLS, api=api))


def text_of(result) -> str:
    return result.content[0].text


async def test_tools_are_listed(fake):
    async with connect(fake) as client:
        names = {t.name for t in (await client.list_tools()).tools}
    assert {"myobu_save_context", "myobu_load_context"} <= names


async def test_save_then_load_round_trip(fake):
    png = b"\x89PNG\r\n\x1a\n\x00\xff"
    async with connect(fake) as client:
        saved = await client.call_tool(
            "myobu_save_context",
            {
                "title": "Port tools",
                "context_markdown": "## Goal\nPort the tools.",
                "files": [
                    {"path": "src/app.py", "text": "print('hi')\n"},
                    {"path": "lib/app.py", "text": "x = 1\n"},  # same base name: must be deduped
                    {"path": "logo.png", "base64": base64.b64encode(png).decode()},
                    {"path": ".env", "text": "SECRET=1"},
                ],
                "passcode": "ABC234",
            },
        )
        assert not saved.is_error, text_of(saved)
        out = text_of(saved)
        assert "saved with 3 file(s)" in out
        assert "Code: ABC234" in out and "Delete token: tok-" in out
        assert "Skipped" in out and ".env" in out

        loaded = await client.call_tool("myobu_load_context", {"code": "abc234"})  # lower case: normalised
    assert not loaded.is_error, text_of(loaded)
    body = text_of(loaded)
    assert "Title: Port tools" in body
    assert "All checksums verified." in body
    assert "## Goal\nPort the tools." in body
    assert "----- file: src/app.py -----\nprint('hi')" in body
    assert "----- file: lib/app.py -----\nx = 1" in body
    assert "logo.png (10 bytes, binary, download from the link)" in body
    assert "SECRET" not in body

    names = [f["name"] for f in next(iter(fake.shares.values()))["files"]]
    assert names == [CONTEXT_NAME, MANIFEST_NAME, "app.py", "app (2).py", "logo.png"]


async def test_load_reports_checksum_mismatch(fake):
    async with connect(fake) as client:
        await client.call_tool(
            "myobu_save_context",
            {"title": "t", "context_markdown": "note", "files": [{"path": "a.txt", "text": "good"}], "passcode": "CODE22"},
        )
        file_id = next(f["file_id"] for f in next(iter(fake.shares.values()))["files"] if f["name"] == "a.txt")
        fake.blobs[file_id] = b"tampered"
        loaded = await client.call_tool("myobu_load_context", {"code": "CODE22"})
    assert "a.txt: checksum mismatch" in text_of(loaded)
    assert "[CHECKSUM MISMATCH]" in text_of(loaded)


async def test_load_unknown_code_is_tool_error(fake):
    async with connect(fake) as client:
        res = await client.call_tool("myobu_load_context", {"code": "NOPE99"})
    assert res.is_error
    assert "No share found" in text_of(res)


async def test_file_needs_exactly_one_content(fake):
    async with connect(fake) as client:
        res = await client.call_tool(
            "myobu_save_context", {"title": "t", "context_markdown": "n", "files": [{"path": "a.txt"}]}
        )
    assert res.is_error
    assert not fake.shares  # nothing uploaded


async def test_blocked_extension_is_tool_error(fake):
    async with connect(fake) as client:
        res = await client.call_tool(
            "myobu_save_context", {"title": "t", "context_markdown": "n", "files": [{"path": "run.sh", "text": "ls"}]}
        )
    assert res.is_error and ".sh" in text_of(res)
    assert not fake.shares


def test_clean_path():
    assert clean_path("C:\\proj\\src\\a.py") == "proj/src/a.py"
    assert clean_path("./src//a.py") == "src/a.py"
    assert clean_path("/etc/x") == "etc/x"


def test_prepare_files_rejects_empty():
    with pytest.raises(FileProblem, match="empty"):
        prepare_files([("a.txt", b"")])
