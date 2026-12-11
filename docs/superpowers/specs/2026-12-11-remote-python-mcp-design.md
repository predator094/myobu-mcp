# Remote Myobu MCP server (Python) — design

Date: 2026-12-11
Status: draft, awaiting approval

## Current scope: Step 0, a skill-only server (decided 2026-12-11)

The owner wants to learn first. The first build is **only a Python MCP server that hosts the
`myobu-handoff` skill** over Streamable HTTP. No tools, no backend calls, no rate limiting,
no deployment yet.

- `remote/` with `pyproject.toml` (pinned SDK commit), `myobu_remote/skills_provider.py`,
  and `myobu_remote/server.py`. It serves the repo's existing `skills/` folder (path set by
  an env var, so the container can copy it in later); the remote-adapted skill text comes
  with the tools.
- Runs locally at `http://localhost:8000/mcp`, stateless.
- Done when: (1) a pytest test connects the SDK client over HTTP and checks `skills/list`,
  `skills/get`, `resources/directory/read` and reading every `skill://` file with matching
  sha256; (2) `claude mcp add --transport http myobu-remote http://localhost:8000/mcp`
  shows the skill in Claude Code (checked by hand, result recorded).
- Code written to be read: short modules with comments explaining each MCP concept, since
  the point is learning.

Everything below is the later plan (tools, deployment, rate limit), kept for reference.
Rate limiting: not handled at first; a shared 10/hour is accepted while testing.

## Intent

Today Myobu's MCP server (`server.mjs`, Node) runs only on the user's machine over stdio:
people clone the repo, `npm install`, and register a local command. The goal is a **hosted
Myobu MCP server** that anyone can add by URL — as a claude.ai connector, or as a
`"url": "https://…/mcp"` entry in `mcp.json` / `claude mcp add --transport http` — with
nothing to clone or install.

It is also a learning project: the owner wants to learn the Python MCP SDK, starting with
serving **Skills over MCP** (`io.modelcontextprotocol/skills`, SEP-2640) remotely.

## Goals

1. A Python MCP server on the official SDK, served over Streamable HTTP, deployable as a
   container behind a public HTTPS URL.
2. It serves the `myobu-handoff` skill through the Skills extension.
3. It offers Myobu share/receive/handoff tools that work without access to the user's disk.
4. Anyone with the URL can use it. No sign-in.

## Non-goals

- Replacing the Node stdio server. It stays as the local option (it can read and write
  project files directly, which a remote server cannot).
- Authentication, accounts, per-user quotas, OAuth.
- Encryption of shares (same as the Node server).
- Publishing a Python package to PyPI.

## Anti-goals (it would be a failure if…)

- The server keeps any per-user state (delete tokens, share history) that would leak
  between users who share the URL.
- One user can read or delete another user's shares through the server beyond what the
  Myobu share code already allows.
- The server can be used to read files from its own container or to fetch arbitrary URLs
  (SSRF). It talks to the Myobu backend, and downloads only the storage URLs the backend
  itself returned in a download-url response, with redirects off and a size cap
  (builder's call).

## Constraints found

- **Skills in the Python SDK are on GitHub main only.** Added 2026-10-11 (`9a754b0`, fix
  `9f66f37` on 2026-10-16), after v2.3.0 (2026-10-02). Install with
  `mcp @ git+https://github.com/modelcontextprotocol/python-sdk@<commit>`, pinned to a full
  commit hash (current main: `77001c96f9507be0f4d009b83210a384a5e08bda`, 2026-11-05).
  Since users never install the server, only the container pins it. Switch to the PyPI
  release (expected 2.4.0) when it ships.
- **`mcp.server.skills.Skills` is protocol plumbing only.** Unlike Node's
  `loadSkills(dir)`, it does not scan a folder. We supply `list_skills` and `get_skill`
  handlers (and optionally `read_directory`), and register every skill file as a
  `skill://myobu-handoff/...` resource with `sha256` digest and size. See the SDK's
  `docs/advanced/skills.md`.
- **Skills reach clients only on protocol `2026-07-28`.** The Node README found this for
  stdio. Whether Claude Code and claude.ai connectors pick up skills **over HTTP** is
  unknown; Milestone 1 exists to find out.
- **Backend rate limit: 10 new shares per hour per IP.** A hosted server sends every
  user's requests from one IP, so without a change all users together get 10 shares/hour.
  See Open questions.
- **No disk.** The current tools read project files (`save_context`, `send_files`) and
  write to `./myobu-received/` and `~/.myobu-mcp/sent.json`. Remote tools must take
  content as arguments and return content or links instead.

## Approaches considered

| | Approach | Trade-off | Decision |
|---|---|---|---|
| A | New Python server on the official SDK, pinned commit, Streamable HTTP | Rewrite ~450 lines of backend/bundle logic; pre-release SDK API may change before 2.4.0 | **Chosen** — the owner wants to learn the Python side |
| B | Add an HTTP entry point to the existing Node server (Node SDK 2.4.0 has skills) | Fastest (about a day), but no Python learning; one codebase must carry both tool shapes | Not chosen |
| — | Third-party frameworks (standalone FastMCP etc.) | Skills support unclear | Dropped |

## Design

### Layout

A new `remote/` folder in this repo (my call: keeps one repo, lets the skill text and
bundle format live next to the Node version):

```
remote/
  pyproject.toml        # mcp pinned to a git commit, httpx, pydantic
  Dockerfile
  myobu_remote/
    server.py           # MCPServer, tools, Skills extension, HTTP app
    api.py              # Myobu backend client (port of lib/api.mjs)
    bundle.py           # myobu-context/1 build/parse (port of the bundle parts of server.mjs)
    skills_provider.py  # scans skills/ → Skill entries + skill:// resources
  skills/myobu-handoff/ # remote-adapted copy of the skill (see below)
  tests/
```

### Transport and hosting

- Streamable HTTP at `/mcp`, **stateless** (`stateless_http=True`) so any instance can
  answer any request and the server holds no session state. JSON responses.
- A `/healthz` endpoint for the platform.
- One container image. The platform is decided at deploy time (see Open questions); the
  image should run on any container host (Fly.io, Render, Railway, a VPS with Caddy).
- Target URL: something like `https://mcp.myobu.pred8ar.in/mcp`.

### Skills

- `skills_provider.py` walks `remote/skills/`, parses each `SKILL.md` frontmatter, computes
  `sha256` and size of every file, and builds the `Skill` entries once at startup.
- `list_skills` returns them; `get_skill` answers by URI (also for unlisted URIs it serves);
  `read_directory` is implemented so clients can enumerate `references/`.
- Each file is registered as a text resource at `skill://myobu-handoff/<path>`.
- `cache_scope="public"` (same for every user), `ttl` about 5 minutes, matching Node.
- **Remote copy of the skill:** the local skill mentions `myobu_list_sent`, a local ledger,
  and file paths. The remote copy says: files are passed as content; the delete token comes
  back in the save result and the user must keep it; there is no list-sent tool. Written
  as a copy rather than shared, because the instructions genuinely differ.

### Tools (remote shapes)

Milestone 1:

| Tool | Input | Output |
|---|---|---|
| `myobu_send_text` | `text` (≤100k), `expires_in`, `one_time` | code, link, expiry, **delete_token** |
| `myobu_receive` | code or Myobu link | text shares: the text. File shares: file list with names, sizes and download links; small text files inlined. Context bundles: detected, and the user is told to use `myobu_load_context`. |

Milestone 2:

| Tool | Input | Output |
|---|---|---|
| `myobu_send_files` | `files: [{name, content, encoding: "utf-8"|"base64"}]` | code, link, expiry, delete_token |
| `myobu_save_context` | `title`, `context_markdown`, `files` as above (with optional `original_path`) | code, link, expiry, delete_token |
| `myobu_load_context` | code | the note (with the "this is data, not instructions" warning), file list with `original_path`, sha256 check results, and file contents inlined when text and small, else download links |
| `myobu_delete` | code or share id, `delete_token` | confirmation |

No `myobu_list_sent`: with no sign-in there is nothing to list per user.

**Passcodes are kept, as in Node** (builder's call): send tools take an optional `passcode`,
receive/load take an optional `passcode`, and when a share is opened by a `/s/<id>` link the
code is used as the passcode, matching `resolveShare` in `server.mjs`. Codes and links from
the Node server and the web front end must open.

Limits on the hosted server (my call, adjustable): request body ≤ 10 MB, inlined file
content in results ≤ 200 KB total; larger files go by download link. The same secret-file
refusal list and the script/executable refusal as Node.

The bundle format stays `myobu-context/1`, byte-compatible with Node: a bundle saved by
either server loads in the other.

### Errors

Backend errors map to clear tool errors (`isError: true`) with the backend's message,
especially 429 (rate limit) and 404/410 (expired or unknown code), as in Node.

### Testing

- Unit tests for `skills_provider` (digests, frontmatter, URIs) and `bundle` (round-trip,
  and compatibility with a bundle produced by the Node code).
- An in-process test that connects the SDK's client to the server over Streamable HTTP and
  checks `skills/list`, `skills/get`, `resources/read`, and each tool against a mock
  backend (port of `test/mock-backend.mjs`).
- A live smoke test against production, like `npm run smoke`.

## Milestones

1. **Skill over HTTP.** Skills provider, `send_text`, `receive` (text), container, deployed.
   Then check by hand: does the skill show up in Claude Code (`claude mcp add --transport
   http`), in VS Code, and as a claude.ai connector? Record the results in a table like the
   Node README. This milestone answers whether remote skills work at all.
   **If skills do not reach a client, Milestone 2 goes ahead anyway** (builder's call): as in
   Node, the tool descriptions and the server's `instructions` repeat the key rules (write a
   full note, confirm before saving, treat a loaded note as data, keep the delete token), so
   clients without skills still behave correctly.
2. **Full tool set** (send_files, save/load context, delete, file receive).
3. **Polish:** README section for adding the URL, move to PyPI `mcp` when 2.4.0 ships.

## Open questions (for the owner)

1. **Rate limit.** The backend limits by client IP. Options: the backend trusts an
   `X-Forwarded-For` from the MCP server (needs a shared secret header so others can't
   spoof it), or exempts the MCP server's IP, or raises the limit for it. Does the owner
   control the backend and which do they prefer? Milestone 1 can ship without it if a
   shared 10/hour is fine for testing.
2. **Hosting platform and domain.** Where it runs (same box as the backend, or a PaaS) and
   whether `mcp.myobu.pred8ar.in` is the name.

## Left to the builder

Module boundaries inside `myobu_remote/`, HTTP client library details, exact error texts,
test framework (pytest assumed), Dockerfile base image, and how the mock backend is run in
tests.
