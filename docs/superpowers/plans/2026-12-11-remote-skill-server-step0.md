# Remote Myobu skill server (Step 0) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Python MCP server that serves the repo's `myobu-handoff` skill over Streamable HTTP at `http://localhost:8000/mcp`, using the Skills extension (SEP-2640).

**Architecture:** `skills_provider.py` walks a skills folder once at startup and builds SDK `Skill` entries (with sha256 digests and sizes) plus the file texts. `server.py` builds an `MCPServer` with the `Skills` extension (list, get, directory read) and registers every file as a `skill://` text resource. `__main__.py` runs it stateless over HTTP.

**Tech Stack:** Python ≥3.11, `uv`, official `mcp` Python SDK from GitHub (pinned commit), PyYAML, pytest + anyio.

**Spec:** `docs/superpowers/specs/2026-12-11-remote-python-mcp-design.md` (section "Current scope: Step 0").

## Global Constraints

- SDK pinned to commit `77001c96f9507be0f4d009b83210a384a5e08bda` of `https://github.com/modelcontextprotocol/python-sdk`, for both `mcp` and `mcp-types` (subdirectory `src/mcp-types`). Never `main`.
- All new code lives under `remote/`. The Node server and the root `skills/` folder are not modified.
- Skills folder: env `MYOBU_SKILLS_DIR`, default the repo's `skills/` (`Path(__file__).resolve().parents[2] / "skills"`).
- HTTP: path `/mcp`, `stateless_http=True`, `json_response=True`, host env `HOST` default `127.0.0.1`, port env `PORT` default `8000`.
- Skill URIs: `skill://<skill-name>/<relative path with forward slashes>`; the skill entry URI is `skill://<name>/SKILL.md`.
- Caching hint on skills results: `cache_scope="public"`, `ttl_ms=300_000` (Node uses the same).
- No tools in Step 0.
- Code is for learning: each module starts with a short docstring explaining the MCP idea it implements; comments explain *why*, briefly.
- Commits as `Anshul Yadav <78707103+predator094@users.noreply.github.com>` (check `git config user.email` first).
- Every `uv`/`pytest` command runs from `remote/`.

## Review Focus

1. **Windows paths:** on Windows `Path` uses `\`; URIs must use `/` (`skill://myobu-handoff/references/receiving.md`). Test in Task 2.
2. **Digest matches served bytes:** the digest must be computed from exactly the text served by `resources/read` (CRLF from git autocrlf included). Test in Task 3 re-hashes what the client reads.
3. **Unknown skill URI in `skills/get`:** must return an MCP error `INVALID_PARAMS`, not crash or 500. Test in Task 3.
4. **Broken SKILL.md** (no frontmatter, or missing `name`/`description`, or `name` ≠ folder name): fail at startup with a message naming the file, not at first request. Test in Task 2.
5. **Non-UTF-8 file in a skill folder:** fail at startup naming the file (Step 0 serves text only). Test in Task 2.

---

### Task 1: Project setup with uv

Explain to the user as you go: `uv init`/`pyproject.toml` declares the project; `[tool.uv.sources]` tells uv to fetch `mcp` from git at a fixed commit instead of PyPI; `uv sync` creates `.venv` and `uv.lock` (the exact resolved versions, committed so every machine gets the same); `uv run X` runs X inside that venv without activating it.

**Files:**
- Create: `remote/pyproject.toml`, `remote/myobu_remote/__init__.py`, `remote/tests/test_setup.py`, `remote/.python-version` (`3.12`)
- Modify: `.gitignore` (add `remote/.venv/`, `__pycache__/`, `.pytest_cache/`)
- Generated, committed: `remote/uv.lock`

**Interfaces:**
- Produces: importable package `myobu_remote`; dependencies `mcp`, `pyyaml`; dev group `pytest`, `anyio`.

- [ ] **Step 1: Write `remote/pyproject.toml`**: project `myobu-remote`, `requires-python = ">=3.11"`, dependencies `["mcp", "pyyaml>=6"]`, `[dependency-groups] dev = ["pytest>=8", "anyio>=4"]`, hatchling build with package `myobu_remote`, and:

```toml
[tool.uv.sources]
mcp = { git = "https://github.com/modelcontextprotocol/python-sdk", rev = "77001c96f9507be0f4d009b83210a384a5e08bda" }
mcp-types = { git = "https://github.com/modelcontextprotocol/python-sdk", rev = "77001c96f9507be0f4d009b83210a384a5e08bda", subdirectory = "src/mcp-types" }
```

- [ ] **Step 2: Write the smoke test** `tests/test_setup.py::test_skills_extension_importable`: imports `from mcp.server.skills import Skills` and `from mcp.client.extensions.skills import Skills as ClientSkills` and asserts both are classes.

- [ ] **Step 3: Sync and run**

Run: `uv python install 3.12; uv sync; uv run pytest -v`
Expected: 1 passed. If `uv sync` fails on version resolution between `mcp` and `mcp-types` (the SDK computes versions from git), report the exact error to the user before trying workarounds.

- [ ] **Step 4: Commit** `remote/pyproject.toml remote/uv.lock remote/.python-version remote/myobu_remote/__init__.py remote/tests/test_setup.py .gitignore` with message `chore(remote): set up Python project with uv and pinned MCP SDK`.

### Task 2: Skills provider (folder → Skill entries)

**Files:**
- Create: `remote/myobu_remote/skills_provider.py`
- Test: `remote/tests/test_skills_provider.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class SkillFile: uri: str; rel_path: str; text: str; mime_type: str`
  - `@dataclass(frozen=True) class LoadedSkill: name: str; skill: mcp.shared.skills.Skill; files: list[SkillFile]`
  - `class SkillLoadError(Exception)`
  - `def load_skills(root: Path) -> list[LoadedSkill]`: one entry per subfolder of `root` that contains `SKILL.md`, sorted by name.
  - `mime_type`: `text/markdown` for `.md`, `application/json` for `.json`, else `text/plain`.

- [ ] **Step 1: Write failing tests** (build fixture skills in `tmp_path`):
  - `test_loads_real_repo_skill`: `load_skills(<repo>/skills)` gives one skill, `name == "myobu-handoff"`, `skill.uri == "skill://myobu-handoff/SKILL.md"`, `skill.frontmatter["name"] == "myobu-handoff"`, and resource URIs equal `{"skill://myobu-handoff/SKILL.md", "skill://myobu-handoff/references/context-template.md", "skill://myobu-handoff/references/receiving.md"}` (no `\` anywhere).
  - `test_digest_and_size_match_text`: for every file, the matching `SkillResource.digest == "sha256:" + sha256(file.text.encode()).hexdigest()` and `size == len(file.text.encode())`.
  - `test_missing_frontmatter_raises`: SKILL.md without `---` block → `SkillLoadError` whose message contains the file path.
  - `test_name_mismatch_raises`: folder `a`, frontmatter `name: b` → `SkillLoadError`.
  - `test_non_utf8_file_raises`: `references/x.bin` with bytes `b"\xff\xfe\x00"` → `SkillLoadError` naming the file.
  - `test_folder_without_skill_md_ignored`: a subfolder with no SKILL.md yields no entry.

- [ ] **Step 2: Run** `uv run pytest tests/test_skills_provider.py -v`. Expected: FAIL (module not found).

- [ ] **Step 3: Implement `load_skills`.** Read each file as bytes, decode UTF-8 (strict), keep the decoded text as served; hash `text.encode("utf-8")`. Frontmatter: text between the first two `---` lines, parsed with `yaml.safe_load`; require `name` and `description`. Build `Skill(uri=..., frontmatter=..., resources=[SkillResource(...)...])`. Relative paths via `path.relative_to(skill_dir).as_posix()`.

- [ ] **Step 4: Run** `uv run pytest -v`. Expected: all pass.

- [ ] **Step 5: Commit** with message `feat(remote): load skills from a folder with digests`.

### Task 3: MCP server with the Skills extension

Explain to the user: `skills/list` and `skills/get` describe a skill (its manifest); the file *contents* are ordinary MCP resources the client reads with `resources/read`; `resources/directory/read` lets a client list a folder like `references/`.

**Files:**
- Create: `remote/myobu_remote/server.py`
- Test: `remote/tests/test_server.py`

**Interfaces:**
- Consumes: `load_skills`, `LoadedSkill`, `SkillFile` from Task 2.
- Produces: `def build_server(skills_root: Path) -> mcp.server.mcpserver.MCPServer` (server name `"myobu-remote"`, `instructions` one line: what Myobu is and that the `myobu-handoff` skill explains handoffs).

- [ ] **Step 1: Write failing tests**, connecting in-process with `mcp.Client(build_server(repo_skills), extensions=[ClientSkills()])` (`@pytest.mark.anyio`):
  - `test_list_skills`: `client.extension(ClientSkills).list_skills()` returns one skill with uri `skill://myobu-handoff/SKILL.md`.
  - `test_get_skill`: `get_skill("skill://myobu-handoff/SKILL.md")` returns 3 resources.
  - `test_get_unknown_skill_is_invalid_params`: `get_skill("skill://nope/SKILL.md")` raises `MCPError` with `code == INVALID_PARAMS`.
  - `test_every_file_readable_and_digest_matches`: for each resource in the skill, `client.read_resource(uri)` returns text whose sha256 equals the manifest digest (Review Focus 2).
  - `test_read_directory_references`: `read_directory("skill://myobu-handoff/references")` returns exactly the two reference file URIs.
  - `test_read_directory_root`: `read_directory("skill://myobu-handoff")` lists `SKILL.md` and the `references` subfolder. Follow the SDK's own convention for subfolder entries: see `tests/server/test_skills.py` at the pinned commit (in `uv`'s git cache, or the GitHub file at that rev).

- [ ] **Step 2: Run** `uv run pytest tests/test_server.py -v`. Expected: FAIL.

- [ ] **Step 3: Implement `build_server`.** Call `load_skills` once. Handlers: `list_skills` returns all `Skill`s; `get_skill` looks up by `params.uri`, else `raise MCPError(code=INVALID_PARAMS, ...)`; `read_directory` lists direct children of `params.uri` from the loaded files (unknown directory → `INVALID_PARAMS`). Set `cache_scope="public"`, `ttl_ms=300_000` on results (check the exact field names on `ListSkillsResult` at the pinned commit). Register each `SkillFile` with `mcp.add_resource(TextResource(uri=..., name=rel_path, mime_type=..., text=...))`. Pattern: SDK `docs_src/skills/tutorial001.py`.

- [ ] **Step 4: Run** `uv run pytest -v`. Expected: all pass.

- [ ] **Step 5: Commit** with message `feat(remote): serve the myobu-handoff skill via the MCP Skills extension`.

### Task 4: Run over HTTP and check it in Claude Code

**Files:**
- Create: `remote/myobu_remote/__main__.py`, `remote/tests/test_http.py`, `remote/README.md`

**Interfaces:**
- Consumes: `build_server` from Task 3.
- Produces: `uv run python -m myobu_remote` serves `http://127.0.0.1:8000/mcp`.

- [ ] **Step 1: Write failing test** `test_http.py::test_skill_over_http`: start `python -m myobu_remote` as a subprocess (`sys.executable`, env `PORT=8765`), wait until the port accepts connections (timeout 15 s), then `Client("http://127.0.0.1:8765/mcp", extensions=[ClientSkills()])` lists `skill://myobu-handoff/SKILL.md` and reads it; always terminate the subprocess.

- [ ] **Step 2: Run** `uv run pytest tests/test_http.py -v`. Expected: FAIL.

- [ ] **Step 3: Implement `__main__.py`**: read `MYOBU_SKILLS_DIR`, `HOST`, `PORT` per Global Constraints; `build_server(root).run("streamable-http", host=..., port=..., streamable_http_path="/mcp", stateless_http=True, json_response=True)`.

- [ ] **Step 4: Run** `uv run pytest -v`. Expected: all pass.

- [ ] **Step 5: Write `remote/README.md`**: what Step 0 is; `uv sync`, `uv run pytest`, `uv run python -m myobu_remote`; `claude mcp add --transport http myobu-remote http://localhost:8000/mcp`; a results table (client, skill seen?) to fill in; a short "uv in 5 commands" glossary.

- [ ] **Step 6: Manual check with the user.** Start the server, have the user run the `claude mcp add` command and open a new Claude Code session, and ask whether `myobu-handoff` appears from `myobu-remote`. Record the answer in the README table. Remove the registration afterwards if the user wants (`claude mcp remove myobu-remote`).

- [ ] **Step 7: Commit** with message `feat(remote): run over Streamable HTTP; add README`.
