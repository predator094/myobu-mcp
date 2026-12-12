import hashlib
from pathlib import Path

import pytest
from mcp import Client
from mcp.client.extensions.skills import Skills as ClientSkills
from mcp.shared.exceptions import MCPError
from mcp.types import INVALID_PARAMS

from myobu_remote.server import build_server

REPO_SKILLS = Path(__file__).resolve().parents[2] / "skills"
SKILL_URI = "skill://myobu-handoff/SKILL.md"

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def connect():
    # Passing the server object (not a URL) runs it in-process: fast, no ports.
    return Client(build_server(REPO_SKILLS), extensions=[ClientSkills()])


async def test_list_skills():
    async with connect() as client:
        skills = await client.extension(ClientSkills).list_skills()
    assert [s.uri for s in skills] == [SKILL_URI]


async def test_get_skill():
    async with connect() as client:
        skill = await client.extension(ClientSkills).get_skill(SKILL_URI)
    assert len(skill.resources) == 3


async def test_get_unknown_skill_is_invalid_params():
    async with connect() as client:
        with pytest.raises(MCPError) as err:
            await client.extension(ClientSkills).get_skill("skill://nope/SKILL.md")
    assert err.value.code == INVALID_PARAMS


async def test_every_file_readable_and_digest_matches():
    async with connect() as client:
        skill = await client.extension(ClientSkills).get_skill(SKILL_URI)
        for res in skill.resources:
            result = await client.read_resource(res.uri)
            text = result.contents[0].text
            assert "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest() == res.digest


async def test_read_directory_references():
    async with connect() as client:
        entries = await client.extension(ClientSkills).read_directory("skill://myobu-handoff/references")
    assert {e.uri for e in entries} == {
        "skill://myobu-handoff/references/context-template.md",
        "skill://myobu-handoff/references/receiving.md",
    }


async def test_read_directory_root():
    async with connect() as client:
        entries = await client.extension(ClientSkills).read_directory("skill://myobu-handoff")
    by_uri = {e.uri: e for e in entries}
    assert set(by_uri) == {SKILL_URI, "skill://myobu-handoff/references"}
    assert by_uri["skill://myobu-handoff/references"].mime_type == "inode/directory"


async def test_server_info_has_logo_and_website():
    import base64

    assets = Path(__file__).resolve().parents[1] / "myobu_remote" / "assets"
    async with connect() as client:
        info = client.server_info
    assert info.name == "myobu-remote"
    assert info.website_url == "https://myobu.pred8ar.in"
    by_mime = {i.mime_type: i for i in info.icons}
    assert set(by_mime) == {"image/svg+xml", "image/png"}
    for mime, name in (("image/svg+xml", "icon.svg"), ("image/png", "icon-180.png")):
        src = by_mime[mime].src
        assert src.startswith(f"data:{mime};base64,")
        assert base64.b64decode(src.split(",", 1)[1]) == (assets / name).read_bytes()
    assert by_mime["image/png"].sizes == ["180x180"]


async def test_send_files_bound_to_card():
    async with connect() as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert tools["myobu_send_files"].meta["ui"]["resourceUri"] == "ui://myobu/share-card.html"
        assert tools["myobu_finish_upload"].meta["ui"]["resourceUri"] == "ui://myobu/share-card.html"
        assert not (tools["myobu_begin_upload"].meta or {}).get("ui")  # nothing to show until the share is live
        res = await client.read_resource("ui://myobu/share-card.html")
    assert res.contents[0].mime_type == "text/html;profile=mcp-app"
    assert "<html" in res.contents[0].text.lower()


def test_card_is_self_contained():
    html = (Path(__file__).resolve().parents[1] / "myobu_remote" / "assets" / "share-card.html").read_text(encoding="utf-8")
    for needle in (
        "ui/initialize",
        "ui/notifications/initialized",
        "ui/notifications/tool-result",
        "tools/call",
        "myobu_delete",
        "ui/open-link",
    ):
        assert needle in html, needle
    assert "<script src=" not in html  # no external scripts: the card is one file
    assert len(html.encode("utf-8")) < 40_000
