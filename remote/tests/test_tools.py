"""The Myobu tools against a fake Myobu backend (no network)."""

import base64
import json
import re
import shlex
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
    """Just enough of the share API: text, init, upload, confirm, lookup, meta, download, delete."""

    def __init__(self):
        self.shares: dict[str, dict] = {}  # share_id -> {type, passcode, one_time, token, files | content}
        self.blobs: dict[str, bytes] = {}
        self.inits: list[dict] = []  # every init request body, in order
        self.n = 0

    def put(self, file_id: str, data: bytes, content_type: str | None) -> httpx2.Response:
        """Storage PUT, as the real presigned URL behaves: size and type are signed."""
        f = next(f for s in self.shares.values() if s["type"] == "files" for f in s["files"] if f["file_id"] == file_id)
        if len(data) != f["size"] or content_type != f["mime"]:
            return httpx2.Response(403, text="<Error><Code>SignatureDoesNotMatch</Code></Error>")
        self.blobs[file_id] = data
        return httpx2.Response(200)

    def _id(self, prefix: str) -> str:
        self.n += 1
        return f"{prefix}{self.n:0{12 - len(prefix)}d}"

    def handler(self, req: httpx2.Request) -> httpx2.Response:
        path, m = req.url.path, req.method
        if m == "POST" and path == "/api/shares/text":
            body = json.loads(req.content)
            sid = self._id("S")
            self.shares[sid] = {"type": "text", "passcode": body["passcode"], "one_time": body["one_time"], "token": "tok-" + sid, "content": body["content"]}
            return httpx2.Response(200, json={"share_id": sid, "delete_token": "tok-" + sid, "url": f"{BASE}/s/{sid}", "expires_at": "2026-12-13T00:00:00"})
        if m == "GET" and (hit := re.fullmatch(r"/api/shares/(\w+)/text", path)):
            share = self.shares[hit[1]]
            if share["one_time"]:
                del self.shares[hit[1]]
            return httpx2.Response(200, json={"content": share["content"]})
        if m == "DELETE" and (hit := re.fullmatch(r"/api/shares/(\w+)", path)):
            share = self.shares.get(hit[1])
            if share is None:
                return httpx2.Response(404, json={"detail": "not found"})
            if req.headers.get("X-Delete-Token") != share["token"]:
                return httpx2.Response(403, json={"detail": "bad token"})
            del self.shares[hit[1]]
            return httpx2.Response(204)
        if m == "POST" and path == "/api/shares/init":
            body = json.loads(req.content)
            sid = self._id("S")
            files = [
                {"file_id": self._id("F"), "name": f["name"], "size": f["size"], "mime": f.get("mime"), "confirmed": False}
                for f in body["file_metadata"]
            ]
            self.shares[sid] = {"type": "files", "status": "pending", "passcode": body["passcode"], "one_time": False, "token": "tok-" + sid, "files": files}
            self.inits.append(body)
            urls = [{"file_id": f["file_id"], "url": f"https://storage.test/{f['file_id']}", "expires_in": 600} for f in files]
            return httpx2.Response(200, json={"share_id": sid, "delete_token": "tok-" + sid, "upload_urls": urls})
        if m == "PUT" and req.url.host == "storage.test":
            return self.put(path.strip("/"), req.content, req.headers.get("Content-Type"))
        if m == "GET" and req.url.host == "storage.test":
            return httpx2.Response(200, content=self.blobs[path.strip("/")])
        if m == "POST" and (hit := re.fullmatch(r"/api/shares/(\w+)/confirm", path)):
            share = self.shares.get(hit[1])
            if share is None or share["status"] != "pending":
                return httpx2.Response(404, json={"detail": "Pending share not found"})
            wanted = set(json.loads(req.content)["file_ids"])
            confirmed_any = False
            for f in share["files"]:
                if f["file_id"] in wanted and not f["confirmed"] and len(self.blobs.get(f["file_id"], b"")) == f["size"]:
                    f["confirmed"] = confirmed_any = True
            if not confirmed_any:
                return httpx2.Response(422, json={"detail": "No files could be verified in storage"})
            if all(f["confirmed"] for f in share["files"]):
                share["status"] = "active"
            return httpx2.Response(200, json={"url": f"{BASE}/s/{hit[1]}", "expires_at": "2026-12-19T00:00:00"})
        if m == "GET" and (hit := re.fullmatch(r"/api/shares/by-passcode/(.+)", path)):
            for sid, s in self.shares.items():
                if s["passcode"] == hit[1]:
                    return httpx2.Response(200, json={"share_id": sid})
            return httpx2.Response(404, json={"detail": "not found"})
        if m == "GET" and (hit := re.fullmatch(r"/api/shares/(\w+)(/files/(\w+)/download-url)?", path)):
            share = self.shares.get(hit[1])
            if share is None or share.get("status") == "pending":
                return httpx2.Response(404, json={"detail": "not found"})
            if req.headers.get("X-Passcode") != share["passcode"]:
                return httpx2.Response(401, json={"detail": "passcode"})
            if hit[3]:
                return httpx2.Response(200, json={"url": f"https://storage.test/{hit[3]}"})
            meta = {"type": share["type"], "one_time": share["one_time"], "expires_at": "2026-12-19T00:00:00"}
            if share["type"] == "files":
                meta["files"] = [{"file_id": f["file_id"], "name": f["name"]} for f in share["files"]]
            return httpx2.Response(200, json=meta)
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
    assert names == {
        "myobu_save_context",
        "myobu_load_context",
        "myobu_send_text",
        "myobu_send_files",
        "myobu_begin_upload",
        "myobu_finish_upload",
        "myobu_receive",
        "myobu_delete",
    }  # no myobu_list_sent: a remote server keeps no ledger


async def test_send_text_then_receive(fake):
    async with connect(fake) as client:
        sent = await client.call_tool("myobu_send_text", {"content": "hello there", "passcode": "TXT234", "one_time": True})
        assert not sent.is_error, text_of(sent)
        assert "one-time" in text_of(sent) and "Delete token: tok-" in text_of(sent)
        got = await client.call_tool("myobu_receive", {"code_or_url": "TXT234"})
        assert not got.is_error, text_of(got)
        assert text_of(got).endswith("\n\nhello there")
        assert "one-time: now deleted" in text_of(got)
        again = await client.call_tool("myobu_receive", {"code_or_url": "TXT234"})
    assert again.is_error and "No share found" in text_of(again)


async def test_send_files_then_receive(fake):
    async with connect(fake) as client:
        sent = await client.call_tool(
            "myobu_send_files",
            {"files": [{"path": "a/notes.md", "text": "# hi\n"}, {"path": "pic.png", "base64": base64.b64encode(b"\x00\xff").decode()}], "passcode": "FIL234"},
        )
        assert not sent.is_error, text_of(sent)
        assert "2 file(s) shared: notes.md, pic.png" in text_of(sent)
        got = await client.call_tool("myobu_receive", {"code_or_url": "FIL234"})
    body = text_of(got)
    assert "Myobu files share: 2 file(s)" in body
    assert "----- file: notes.md -----\n# hi" in body
    assert "pic.png (2 bytes, binary, download from the link)" in body


async def test_send_files_structured_content(fake):
    async with connect(fake) as client:
        sent = await client.call_tool(
            "myobu_send_files",
            {"files": [{"path": "a/notes.md", "text": "# hi\n"}, {"path": ".env", "text": "K=V"}], "passcode": "FIL234"},
        )
    assert not sent.is_error, text_of(sent)
    sc = sent.structured_content
    assert sc["code"] == "FIL234"
    assert sc["url"].endswith("/s/" + sc["share_id"])
    assert sc["delete_token"].startswith("tok-")
    assert sc["expires_at"]
    assert sc["files"] == [{"name": "notes.md", "size": 5}]
    assert sc["skipped"] == [".env"]
    assert "Code: FIL234" in text_of(sent)  # the text result is unchanged


async def test_send_files_keeps_old_text_and_result_key(fake):
    # Clients that read structured content instead of the text must still get the full
    # text, under the same "result" key the tool returned before the card existed.
    async with connect(fake) as client:
        sent = await client.call_tool(
            "myobu_send_files", {"files": [{"path": "a.md", "text": "x"}, {"path": ".env", "text": "K=V"}], "passcode": "OLD234"}
        )
    text = text_of(sent)
    sid = sent.structured_content["share_id"]
    assert text == "\n".join(
        [
            "1 file(s) shared: a.md",
            "Code: OLD234",
            f"Link: {BASE}/s/{sid}",
            "Expires: 2026-12-19T00:00:00Z",
            f"Share id: {sid}",
            f"Delete token: tok-{sid}",
            "This server keeps no copy of the share id and delete token. To revoke the share early, call myobu_delete with "
            "both; tell the user to keep them if they may want to do that from another chat.",
            "Skipped (looks like a secrets file, not uploaded): .env",
        ]
    )
    assert sent.structured_content["result"] == text


async def test_send_files_error_has_no_structured_content(fake):
    async with connect(fake) as client:
        res = await client.call_tool("myobu_send_files", {"files": [{"path": ".env", "text": "K=V"}]})
    assert res.is_error
    assert res.structured_content is None


async def test_send_files_only_secrets_is_error(fake):
    async with connect(fake) as client:
        res = await client.call_tool("myobu_send_files", {"files": [{"path": ".env", "text": "K=V"}]})
    assert res.is_error and "Nothing to send" in text_of(res)
    assert not fake.shares


async def test_receive_opens_a_bundle(fake):
    async with connect(fake) as client:
        await client.call_tool("myobu_save_context", {"title": "t", "context_markdown": "the note", "passcode": "BUN234"})
        got = await client.call_tool("myobu_receive", {"code_or_url": "BUN234"})
    assert "Myobu CONTEXT BUNDLE" in text_of(got) and "the note" in text_of(got)


async def test_load_context_refuses_plain_share(fake):
    async with connect(fake) as client:
        await client.call_tool("myobu_send_text", {"content": "x", "passcode": "PLN234"})
        res = await client.call_tool("myobu_load_context", {"code": "PLN234"})
    assert res.is_error and "myobu_receive" in text_of(res)


async def test_delete(fake):
    async with connect(fake) as client:
        sent = await client.call_tool("myobu_send_text", {"content": "x"})
        sid = re.search(r"Share id: (\S+)", text_of(sent))[1]
        token = re.search(r"Delete token: (\S+)", text_of(sent))[1]

        wrong = await client.call_tool("myobu_delete", {"share_id": sid, "delete_token": "nope"})
        assert wrong.is_error and "rejected" in text_of(wrong)
        assert sid in fake.shares

        ok = await client.call_tool("myobu_delete", {"share_id": sid, "delete_token": token})
        assert not ok.is_error and f"Deleted share {sid}" in text_of(ok)
        assert sid not in fake.shares

        gone = await client.call_tool("myobu_delete", {"share_id": sid, "delete_token": token})
    assert not gone.is_error and "already gone" in text_of(gone)


async def test_delete_validates_share_id(fake):
    async with connect(fake) as client:
        res = await client.call_tool("myobu_delete", {"share_id": "../x", "delete_token": "t"})
    assert res.is_error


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


# ── Direct upload: myobu_begin_upload → curl → myobu_finish_upload ─────────────


def curl_commands(text: str) -> list[list[str]]:
    """The curl commands in a begin_upload result, split as a shell would."""
    return [shlex.split(line.strip()) for line in text.splitlines() if line.strip().startswith("curl ")]


def run_curl(fake: FakeMyobu, argv: list[str], files: dict[str, bytes]) -> int:
    """Do what `curl -T <path> -H 'Content-Type: x' <url>` does, against the fake storage."""
    path = argv[argv.index("-T") + 1]
    ctype = argv[argv.index("-H") + 1].removeprefix("Content-Type: ")
    url = argv[-1]
    assert url.startswith("https://storage.test/")
    return fake.put(url.rsplit("/", 1)[1], files[path], ctype).status_code


def ticket_of(text: str) -> str:
    return re.search(r"upload_ticket: (\S+)", text)[1]


JPEG = b"\xff\xd8\xff" + b"x" * 5000


async def test_begin_upload_returns_signed_curl_commands(fake):
    async with connect(fake) as client:
        res = await client.call_tool(
            "myobu_begin_upload",
            {"files": [{"path": "/mnt/data/My Photo.jpg", "size": len(JPEG)}, {"path": "notes.md", "size": 12}, {"path": ".env", "size": 9}], "passcode": "UPL234"},
        )
    assert not res.is_error, text_of(res)
    text = text_of(res)
    cmds = curl_commands(text)
    assert len(cmds) == 2  # .env skipped
    assert cmds[0][cmds[0].index("-T") + 1] == "/mnt/data/My Photo.jpg"  # the path as given, quoted for the shell
    assert "Content-Type: image/jpeg" in cmds[0] and "Content-Type: text/markdown" in cmds[1]
    assert "storage.test" in text  # the host to allowlist is named
    assert "Skipped (looks like a secrets file, not uploaded): .env" in text
    assert fake.inits[0]["file_metadata"] == [
        {"name": "My Photo.jpg", "size": len(JPEG), "mime": "image/jpeg"},
        {"name": "notes.md", "size": 12, "mime": "text/markdown"},
    ]
    assert fake.inits[0]["passcode"] == "UPL234"


async def test_direct_upload_round_trip(fake):
    files = {"pic.jpg": JPEG}
    async with connect(fake) as client:
        begun = await client.call_tool("myobu_begin_upload", {"files": [{"path": "pic.jpg", "size": len(JPEG)}], "passcode": "RND234"})
        # Not live before finish.
        early = await client.call_tool("myobu_receive", {"code_or_url": "RND234"})
        assert early.is_error

        for argv in curl_commands(text_of(begun)):
            assert run_curl(fake, argv, files) == 200
        done = await client.call_tool("myobu_finish_upload", {"upload_ticket": ticket_of(text_of(begun))})
        assert not done.is_error, text_of(done)
        got = await client.call_tool("myobu_receive", {"code_or_url": "RND234"})

    text = text_of(done)
    assert "1 file(s) shared: pic.jpg" in text and "Code: RND234" in text and "Delete token: tok-" in text
    sc = done.structured_content  # the share card
    assert sc["code"] == "RND234" and sc["files"] == [{"name": "pic.jpg", "size": len(JPEG)}]
    assert sc["url"].endswith("/s/" + sc["share_id"]) and sc["result"] == text
    assert "pic.jpg (5003 bytes, binary" in text_of(got)


async def test_finish_before_upload_explains_and_can_retry(fake):
    files = {"a.txt": b"hello"}
    async with connect(fake) as client:
        begun = await client.call_tool("myobu_begin_upload", {"files": [{"path": "a.txt", "size": 5}], "passcode": "RTY234"})
        ticket = ticket_of(text_of(begun))
        early = await client.call_tool("myobu_finish_upload", {"upload_ticket": ticket})
        assert early.is_error and "curl" in text_of(early)

        for argv in curl_commands(text_of(begun)):
            run_curl(fake, argv, files)
        done = await client.call_tool("myobu_finish_upload", {"upload_ticket": ticket})
    assert not done.is_error, text_of(done)


async def test_finish_with_some_files_missing_is_error_until_all_arrive(fake):
    files = {"a.txt": b"aaa", "b.txt": b"bbbb"}
    async with connect(fake) as client:
        begun = await client.call_tool(
            "myobu_begin_upload", {"files": [{"path": "a.txt", "size": 3}, {"path": "b.txt", "size": 4}], "passcode": "PRT234"}
        )
        first, second = curl_commands(text_of(begun))
        run_curl(fake, first, files)
        ticket = ticket_of(text_of(begun))
        partial = await client.call_tool("myobu_finish_upload", {"upload_ticket": ticket})
        assert partial.is_error and "not live yet" in text_of(partial)

        run_curl(fake, second, files)
        done = await client.call_tool("myobu_finish_upload", {"upload_ticket": ticket})
    assert not done.is_error, text_of(done)
    assert "2 file(s) shared: a.txt, b.txt" in text_of(done)


async def test_finish_twice_returns_the_share_again(fake):
    files = {"a.txt": b"hello"}
    async with connect(fake) as client:
        begun = await client.call_tool("myobu_begin_upload", {"files": [{"path": "a.txt", "size": 5}], "passcode": "TWC234"})
        for argv in curl_commands(text_of(begun)):
            run_curl(fake, argv, files)
        ticket = ticket_of(text_of(begun))
        await client.call_tool("myobu_finish_upload", {"upload_ticket": ticket})
        again = await client.call_tool("myobu_finish_upload", {"upload_ticket": ticket})
    assert not again.is_error, text_of(again)
    assert "Code: TWC234" in text_of(again)


async def test_wrong_size_upload_is_refused_by_storage(fake):
    async with connect(fake) as client:
        begun = await client.call_tool("myobu_begin_upload", {"files": [{"path": "a.txt", "size": 5}]})
    (argv,) = curl_commands(text_of(begun))
    assert run_curl(fake, argv, {"a.txt": b"much longer than declared"}) == 403


async def test_begin_upload_checks_before_creating_a_share(fake):
    async with connect(fake) as client:
        blocked = await client.call_tool("myobu_begin_upload", {"files": [{"path": "run.sh", "size": 10}]})
        too_big = await client.call_tool("myobu_begin_upload", {"files": [{"path": "a.bin", "size": 101 * 1024 * 1024}]})
        only_secrets = await client.call_tool("myobu_begin_upload", {"files": [{"path": "id_rsa", "size": 10}]})
        empty = await client.call_tool("myobu_begin_upload", {"files": [{"path": "a.txt", "size": 0}]})
    assert blocked.is_error and ".sh" in text_of(blocked)
    assert too_big.is_error and "100 MB" in text_of(too_big)
    assert only_secrets.is_error and "Nothing to send" in text_of(only_secrets)
    assert empty.is_error
    assert not fake.shares


async def test_finish_rejects_a_mangled_ticket(fake):
    async with connect(fake) as client:
        res = await client.call_tool("myobu_finish_upload", {"upload_ticket": "not-a-ticket"})
    assert res.is_error and "upload_ticket" in text_of(res)
