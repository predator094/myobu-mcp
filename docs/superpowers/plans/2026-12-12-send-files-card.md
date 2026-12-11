# Share card for myobu_send_files Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `myobu_send_files` on the remote server shows a Myobu-styled share card (code, link, files, delete) in MCP Apps hosts, and unchanged text elsewhere.

**Architecture:** The tool moves onto the SDK's `mcp.server.apps.Apps` extension, bound to one `ui://` HTML resource, and returns its usual text plus structured content. The card is a single self-contained HTML file (plain CSS + hand-written JS bridge over `postMessage` JSON-RPC) that renders the structured content and calls `myobu_delete` through the host. Tested in the ext-apps `examples/basic-host`, then once in Claude Desktop.

**Tech Stack:** Python 3.12, `mcp` (pinned git commit, `mcp.server.apps`), pytest + anyio; plain HTML/CSS/JS; Node/npm only for the external test host.

**Spec:** `docs/superpowers/specs/2026-12-12-send-files-card-design.md`

## Global Constraints

- Clients without MCP Apps get exactly today's `myobu_send_files` text (same lines, same order).
- Tool name, input schema and description of `myobu_send_files` do not change.
- Card URI: `ui://myobu/share-card.html`, served as `text/html;profile=mcp-app`.
- Structured content keys, exactly: `code, url, expires_at, share_id, delete_token, files[{name, size}], skipped[]`.
- Card look follows HTH_v2 `frontend/components/views/SentView.tsx` and `components/ui.tsx`; colour tokens from `frontend/app/globals.css` (`day` and `night` blocks only, without the `--pc-*` scenery tokens).
- Host theme `light` → Myobu `day`, `dark` → `night`.
- Delete token hidden until "Show" is pressed.
- No build step, no JS dependencies in the card. Fonts: Fredoka + Nunito from Google Fonts, system fallback.
- MCP Apps protocol version string: `2026-01-26`.
- Commits use the repo's configured identity (Anshul Yadav, personal noreply email) and end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never commit `remote/learn/skills_step_by_step.ipynb`.

## Review Focus

1. **Tool result arrives before the card is ready, or `structuredContent` is missing** (old host, error result): the card must render whenever `ui/notifications/tool-result` arrives, and show the text content plainly if there is no structured content. Pinned in Task 2's manual checklist and Task 1's test that error results carry no structured content.
2. **Delete fails** (wrong token → tool error, share already gone, host refuses `tools/call`): the card shows the message and does not claim success; the button stays usable. Task 2 checklist.
3. **Clipboard not granted** in the iframe: Copy falls back to selecting the text with a "Select & copy manually" label, as `CopyButton` does. Task 2 checklist.
4. **Many or long file names** (up to 100 files, long paths): rows truncate with a `title` tooltip, list scrolls past ~6 rows; `skipped` secrets are listed. Task 1 test for `skipped` in structured content; Task 2 checklist for layout.
5. **Theme changes mid-session** (`ui/notifications/host-context-changed`): the card switches day/night without reload. Task 2 checklist.

---

### Task 1: send_files as an Apps tool with structured content

**Files:**
- Modify: `remote/myobu_remote/tools.py` (move `send_files` out of `register_tools`; add `register_app_tools`)
- Modify: `remote/myobu_remote/server.py` (create `Apps`, register app tools and card resource, pass to `MCPServer(extensions=[...])`)
- Create: `remote/myobu_remote/assets/share-card.html` (placeholder for now: a minimal valid HTML document)
- Test: `remote/tests/test_tools.py`, `remote/tests/test_server.py`

**Interfaces:**
- Produces: in `tools.py`: `CARD_URI = "ui://myobu/share-card.html"`; `register_app_tools(apps: Apps, api: MyobuApi) -> None`; `register_tools(mcp, api)` keeps the other five tools. `send_files` returns `CallToolResult(content=[TextContent(type="text", text=<today's text>)], structured_content={...})` with the Global Constraints keys; `files` items are `{"name": str, "size": int}` (upload names after dedupe), `skipped` is `list[str]`. Errors still raise `ToolError` (no structured content).
- Produces: in `server.py`: `build_server` registers `CARD_URI` via `apps.add_html_resource(CARD_URI, html, csp=ResourceCsp(resource_domains=["https://fonts.googleapis.com", "https://fonts.gstatic.com"]), permissions=ResourcePermissions(clipboard_write={}), prefers_border=False)`, html read from `assets/share-card.html`.

Note: `Apps` tools are consumed when `MCPServer` is constructed, so `register_app_tools` must run before `MCPServer(...)`; `register_tools(mcp, api)` still runs after. Reuse the existing `MyobuError/FileProblem → ToolError` wrapping for the app tool (factor the wrapper out of `register_tools` into a module-level helper).

- [ ] **Step 1: Write the failing tests**

In `test_tools.py`, extend `test_send_files_then_receive` (or add `test_send_files_structured_content`):
```python
sent = await client.call_tool("myobu_send_files", {"files": [
    {"path": "a/notes.md", "text": "# hi\n"}, {"path": ".env", "text": "K=V"}], "passcode": "FIL234"})
sc = sent.structured_content
assert sc["code"] == "FIL234"
assert sc["url"].endswith("/s/" + sc["share_id"])
assert sc["delete_token"].startswith("tok-")
assert sc["files"] == [{"name": "notes.md", "size": 5}]
assert sc["skipped"] == [".env"]
assert "Code: FIL234" in text_of(sent)          # text unchanged
```
Add `test_send_files_error_has_no_structured_content`: only-secrets call → `is_error` and `structured_content is None`.

In `test_server.py` add `test_send_files_bound_to_card`:
```python
tools = {t.name: t for t in (await client.list_tools()).tools}
assert tools["myobu_send_files"].meta["ui"]["resourceUri"] == "ui://myobu/share-card.html"
res = await client.read_resource("ui://myobu/share-card.html")
assert res.contents[0].mime_type == "text/html;profile=mcp-app"
assert "<html" in res.contents[0].text.lower()
```
(`meta` / `mime_type` attribute names: check the pinned `mcp_types` models if these differ.)

- [ ] **Step 2: Run to verify they fail**

Run: `cd remote && uv run pytest -q tests/test_tools.py tests/test_server.py`
Expected: FAIL (`structured_content` is None; `meta` has no `ui`).

- [ ] **Step 3: Implement** per the Interfaces block. Keep `myobu_send_files`'s name, title, description and parameters identical; pass them via `apps.tool(resource_uri=CARD_URI, name=..., title=..., description=...)`.

- [ ] **Step 4: Run the full suite**

Run: `cd remote && uv run pytest -q`
Expected: all pass (30 existing + new). `test_tools_are_listed` still lists the same six names.

- [ ] **Step 5: Commit**

```bash
git add remote/myobu_remote/tools.py remote/myobu_remote/server.py remote/myobu_remote/assets/share-card.html remote/tests/test_tools.py remote/tests/test_server.py
git commit -m "feat(remote): bind myobu_send_files to an MCP Apps share card"
```

### Task 2: The share card

**Files:**
- Modify: `remote/myobu_remote/assets/share-card.html` (the real card)
- Test: `remote/tests/test_server.py` (static checks), manual run in basic-host
- Create: `remote/README-apps.md` (how to run the card locally, ≤ 30 lines)

**Interfaces:**
- Consumes: Task 1's structured content keys and `CARD_URI`; the server tool `myobu_delete(share_id, delete_token)` whose success text starts `Deleted share` or contains `already gone`.

- [ ] **Step 1: Read the ext-apps View source for the handshake.** Clone `https://github.com/modelcontextprotocol/ext-apps` into the session scratchpad (not the repo). From `src/app.ts` (or the file defining the `App` class) and `examples/basic-host/src/implementation.ts`, write down: the exact `ui/initialize` request params (app info / capabilities field names), what the host replies (`hostContext.theme`), and whether basic-host grants `clipboard-write`. These decide the bridge code; do not guess them.

- [ ] **Step 2: Write the failing static test** `test_card_is_self_contained` in `test_server.py`: the card text contains `ui/initialize`, `ui/notifications/initialized`, `ui/notifications/tool-result`, `tools/call`, `myobu_delete`, `ui/open-link`; contains no `<script src=`; is under 40 KB.

- [ ] **Step 3: Run it** — `cd remote && uv run pytest -q tests/test_server.py::test_card_is_self_contained` → FAIL.

- [ ] **Step 4: Build the card.** Sections and copy, top to bottom (wording from `SentView.tsx` where it exists):
  - `StatusPill`: `Delivered · fades in <relative time>` (relative from `expires_at`, e.g. `23 h`, `6 d`).
  - Code block: label `Your access code`, the code in Fredoka 38px with 10px letter-spacing, `Copy code` button (`CopyButton` behaviour: `Copied ✓` for 1.8 s, `Select & copy manually` on failure).
  - Link row (chip background): truncated URL + `Copy link`.
  - Files: one `FileRow` per file (glyph, name, human size `30 B` / `2.4 KB` / `1.2 MB`); list scrolls past 6 rows. If `skipped` is non-empty: a soft line `Skipped (looks like a secret): .env, …`.
  - Recall box (dashed ember border): title `Recall token — for you, not the recipient`; token shown as `••••••••••` with `Show`/`Hide` and `Copy`; `Delete` (danger variant). Delete → inline confirm `Delete this share for everyone? This can't be undone.` with `Delete` / `Cancel` → `tools/call myobu_delete` → on success the status pill turns ember: `Deleted`, the buttons disable; on tool error show the error text in `ErrorText` style and keep `Delete` usable.
  - Footer: `Open on Myobu →` button → `ui/open-link {url}`.
  - Before any result: `Spinner` with `Waiting for the share…`. Result without structured content: show its text content in a `<pre>`.
  - Bridge: JSON-RPC 2.0 over `window.parent.postMessage`, request ids and a pending-promise map; after the initialize reply send `ui/notifications/initialized`; handle `ui/notifications/tool-result` and `ui/notifications/host-context-changed`; send `ui/notifications/size-changed` from a `ResizeObserver` on `document.body`.
  - Theme: set `data-theme` on `<html>` from `hostContext.theme` (`light`→`day`, `dark`→`night`); default `day`. Respect `prefers-reduced-motion` as `globals.css` does.

- [ ] **Step 5: Run the static test** → PASS; full suite `cd remote && uv run pytest -q` → all pass.

- [ ] **Step 6: Manual check in basic-host.** Start the server (`cd remote && uv run python -m myobu_remote`). In the scratchpad clone: `cd examples/basic-host && npm install`, then (PowerShell) `$env:SERVERS='["http://127.0.0.1:8000/mcp"]'; npm run start`, open `http://localhost:8080`. Call `myobu_send_files` with one text file, one base64 PNG and one `.env`. Check, and fix the card until all hold:
  - card renders; code, link, two files, skipped `.env` shown
  - Copy code / Copy link work, or show `Select & copy manually`
  - Show/Hide reveals the token
  - Delete with confirm → `Deleted`; calling `myobu_receive` on the code then reports no share found
  - Delete again (or with the server stopped) → error text shown, no false success
  - `Open on Myobu →` asks the host to open the link
  - switching the host to dark (if basic-host offers it) changes to night colours
  - 20 files with long names: rows truncate, list scrolls
  Live shares made here expire in 24 h by default; pass `"expires_in": 3600` and delete them in the test.

- [ ] **Step 7: Write `remote/README-apps.md`**: what the card is, the basic-host commands from Step 6, and the Claude Desktop config from Task 3.

- [ ] **Step 8: Commit**

```bash
git add remote/myobu_remote/assets/share-card.html remote/tests/test_server.py remote/README-apps.md
git commit -m "feat(remote): Myobu share card for myobu_send_files"
```

### Task 3: Final check in Claude Desktop

**Files:** none in the repo (Desktop config is the user's; show them the snippet, do not edit it without asking).

- [ ] **Step 1:** Give the user this entry for `claude_desktop_config.json` (`%APPDATA%\Claude\` on Windows):
```json
{ "mcpServers": { "myobu-remote": { "command": "npx", "args": ["-y", "mcp-remote", "http://127.0.0.1:8000/mcp"] } } }
```
- [ ] **Step 2:** With the server running and Desktop restarted, the user asks Claude to send a small file via Myobu. Expected: the share card appears in the chat; Delete works. Record what differs from basic-host and fix the card if needed (re-run Task 2 Step 5 and commit as `fix(remote): …`).
