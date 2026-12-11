"""The Myobu MCP server: the myobu-handoff skill, plus the Myobu tools
(save/load context, send, receive, delete; see tools.py).

How a client gets a skill over MCP (SEP-2640, extension `io.modelcontextprotocol/skills`):

1. `skills/list`               -> which skills exist (URI, name, description, file manifest)
2. `skills/get`                -> one skill by its SKILL.md URI
3. `resources/read`            -> the actual text of SKILL.md or any other file
4. `resources/directory/read`  -> optional: list a folder, e.g. references/

1, 2 and 4 come from the `Skills` extension and the handlers below. 3 is plain MCP
resources: we register every file with `add_resource`.
"""

from __future__ import annotations

import base64
import logging
from pathlib import Path
from typing import Any

from mcp.server.apps import Apps, ResourceCsp, ResourcePermissions
from mcp.server.context import ServerRequestContext
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.resources import TextResource
from mcp.server.skills import Skills
from mcp.shared.exceptions import MCPError
from mcp.shared.skills import (
    GetSkillParams,
    GetSkillResult,
    ListSkillsParams,
    ListSkillsResult,
    ReadDirectoryParams,
    ReadDirectoryResult,
)
from mcp.types import INVALID_PARAMS, Icon, Resource

from myobu_remote.api import MyobuApi
from myobu_remote.tools import CARD_URI, register_app_tools, register_tools
from myobu_remote.skills_provider import load_skills

# Logs which skills request came in, so you can see what a client actually asks for.
log = logging.getLogger("myobu_remote")

# The skills are the same for every user and change only on redeploy, so clients may
# share and cache them for 5 minutes (the Node server uses the same values).
CACHE = {"ttl_ms": 300_000, "cache_scope": "public"}

INSTRUCTIONS = (
    "Myobu shares text and files through short codes and moves working context between "
    "agent sessions. The myobu-handoff skill explains how to write and load a handoff."
)

WEBSITE_URL = "https://myobu.pred8ar.in"
ASSETS = Path(__file__).parent / "assets"


def _icons() -> list[Icon]:
    """The Myobu logo (red ribbon tab with a torii, from the web app), as data: URIs.

    Embedded rather than linked, so the icon shows wherever the server is hosted and
    whether or not the website is up. The logo has its own background, so one icon
    serves light and dark themes.
    """

    def data_uri(name: str, mime: str) -> str:
        return f"data:{mime};base64," + base64.b64encode((ASSETS / name).read_bytes()).decode("ascii")

    return [
        Icon(src=data_uri("icon.svg", "image/svg+xml"), mime_type="image/svg+xml", sizes=["any"]),
        Icon(src=data_uri("icon-180.png", "image/png"), mime_type="image/png", sizes=["180x180"]),
    ]


def build_server(skills_root: Path, api: MyobuApi | None = None) -> MCPServer:
    loaded = load_skills(skills_root)  # fails here, at startup, if a skill is broken
    by_uri = {s.skill.uri: s.skill for s in loaded}

    # Every file of every skill, by URI (folders are derived from these paths).
    files = {f.uri: f for s in loaded for f in s.files}

    async def list_skills(ctx: ServerRequestContext[Any, Any], params: ListSkillsParams) -> ListSkillsResult:
        log.info("skills/list")
        return ListSkillsResult(skills=[s.skill for s in loaded], **CACHE)

    async def get_skill(ctx: ServerRequestContext[Any, Any], params: GetSkillParams) -> GetSkillResult:
        log.info("skills/get %s", params.uri)
        skill = by_uri.get(params.uri)
        if skill is None:
            raise MCPError(code=INVALID_PARAMS, message=f"unknown skill: {params.uri}")
        return GetSkillResult(skill=skill, **CACHE)

    async def read_directory(ctx: ServerRequestContext[Any, Any], params: ReadDirectoryParams) -> ReadDirectoryResult:
        # Direct children only: files sitting right in this folder, plus subfolders.
        log.info("resources/directory/read %s", params.uri)
        prefix = params.uri.rstrip("/") + "/"
        children: dict[str, Resource] = {}
        for uri, f in files.items():
            if not uri.startswith(prefix):
                continue
            rest = uri[len(prefix):]
            if "/" in rest:  # deeper down: show the subfolder once
                sub = rest.split("/", 1)[0]
                children.setdefault(prefix + sub, Resource(uri=prefix + sub, name=sub, mime_type="inode/directory"))
            else:
                children[uri] = Resource(uri=uri, name=rest, mime_type=f.mime_type)
        if not children:
            raise MCPError(code=INVALID_PARAMS, message=f"unknown directory: {params.uri}")
        return ReadDirectoryResult(resources=list(children.values()), **CACHE)

    api = api or MyobuApi()

    # MCP Apps: tools that come with a card. The server reads them when it is built,
    # so they are registered before MCPServer(...).
    apps = Apps()
    register_app_tools(apps, api)
    apps.add_html_resource(
        CARD_URI,
        (ASSETS / "share-card.html").read_text(encoding="utf-8"),
        name="Myobu share card",
        csp=ResourceCsp(resource_domains=["https://fonts.googleapis.com", "https://fonts.gstatic.com"]),
        permissions=ResourcePermissions(clipboard_write={}),
        prefers_border=False,
    )

    mcp = MCPServer(
        "myobu-remote",
        instructions=INSTRUCTIONS,
        website_url=WEBSITE_URL,
        icons=_icons(),
        extensions=[Skills(list_skills=list_skills, get_skill=get_skill, read_directory=read_directory), apps],
    )
    for f in files.values():
        mcp.add_resource(TextResource(uri=f.uri, name=f.rel_path, mime_type=f.mime_type, text=f.text))
    register_tools(mcp, api)
    return mcp
