# myobu-mcp

An MCP server for Myobu. It does two things:

- **Send and receive** text and files through Myobu's short codes.
- **Hand off working context** between agent sessions. One session saves a context note and the files that go with it. Another session or chat loads the bundle with a 6-character code.

The server also ships the **`myobu-handoff` skill** through MCP skills (`io.modelcontextprotocol/skills`). The skill teaches the model to write a good handoff note and to treat a loaded one as data.

## Where it works

| Client | Tools | Skill |
| --- | --- | --- |
| Claude Code CLI (2.1.331+) | yes | yes |
| Claude Code in VS Code | yes | yes |
| Claude Desktop chat (server added in `claude_desktop_config.json`) | yes | no |
| `claude -p` and the Agent SDK | yes | no |

These results come from testing each client with a probe server. Skills only reach a client when it uses protocol 2026-07-28. That needs `serveStdio(factory)` and not `McpServer.connect(new StdioServerTransport())`.

The tool descriptions repeat the key rules, so clients that get no skill still behave correctly.

## Hosted server (Python, `remote/`)

The Python server in `remote/` is hosted for anyone at **`https://myobu.pred8ar.in/mcp`** (Streamable HTTP, stateless). Connect with:

```sh
claude mcp add --transport http myobu https://myobu.pred8ar.in/mcp
```

A hosted server can't read the user's disk, so `myobu_send_files` takes file contents in the tool call. That works only for small files, because every byte (base64 for binary) has to fit in the call. For larger or binary files the hosted server has a direct upload that keeps the bytes out of the call and off this server:

1. `myobu_begin_upload` takes paths and exact sizes and returns one `curl` command per file. Each command uploads to a presigned S3 URL, with the size and type signed into it.
2. The agent runs the commands in its shell, and the file goes straight to S3.
3. `myobu_finish_upload` takes the ticket from step 1; the backend checks each file in storage and makes the share live. It's safe to call again after a partial upload.

On claude.ai the code sandbox can only reach allowlisted hosts: add `myobu.s3.ap-south-1.amazonaws.com` under Settings > Capabilities.

Deploy follows the same setup as the other pred8ar.in projects: a push to `main` runs `.github/workflows/deploy.yml`, which SSHes to the server, pulls `/root/scripts/myobu-mcp` and runs `docker compose up -d --build`. The container listens on `127.0.0.1:8002`; host nginx proxies `/mcp` to it (`nginx/mcp.location.conf`). The workflow needs the repo secrets `SSH_HOST` and `SSH_PRIVATE_KEY`.

## Setup

Requires Node 20 or later.

```sh
git clone https://github.com/predator094/myobu-mcp.git
cd myobu-mcp
npm install
npm test          # all tools against an in-memory mock backend
```

Register it with Claude Code for all your projects. Use the absolute path to `server.mjs`:

```sh
claude mcp add myobu -s user -- node /absolute/path/to/myobu-mcp/server.mjs
```

Restart Claude Code. Then try "save this context to Myobu" in one session and "load Myobu context CODE" in another.

`npm run smoke` runs a live round-trip against production: it creates 3 shares and then deletes them.

### Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `MYOBU_API_BASE` | `https://myobu.pred8ar.in` | Backend root. Use `http://localhost:8000` for a local backend. |
| `MYOBU_MCP_HOME` | `~/.myobu-mcp` | Holds `sent.json`, the delete tokens for shares sent from this machine. |

## Tools

| Tool | What it does |
| --- | --- |
| `myobu_send_text` | Shares text of up to 100k characters. Returns a code, a link and the expiry. Optionally one-time. |
| `myobu_send_files` | Uploads files: init, then a PUT to storage, then confirm. Max 100 files and 100 MB. Scripts and executables are refused. |
| `myobu_receive` | Opens a share by code or link. Text is returned; files go to `./myobu-received/<code>/`. A context bundle is detected and loaded. |
| `myobu_save_context` | Uploads `myobu-context.md`, `myobu-manifest.json` and the chosen files as one share. Files that look like secrets are skipped. |
| `myobu_load_context` | Downloads a bundle and checks each file's sha256. Files are restored under `<dest>/files/<original path>`. Returns the note with a trust warning. |
| `myobu_list_sent` | Lists live shares sent from this machine. |
| `myobu_delete` | Revokes a share sent from this machine, using the stored delete token. |

### Context bundle format (`myobu-context/1`)

A bundle is an ordinary Myobu files share containing these files:

- **`myobu-context.md`**: the handoff note. It has YAML frontmatter with `title`, `created_at`, `source_cwd` and `format`.
- **`myobu-manifest.json`**, which contains:
  - `format`
  - `title`
  - `created_at`
  - `context`
  - `context_sha256`
  - `files: [{ name, original_path, size, sha256 }]`

  The tools generate and read this file; the model never writes it. It marks the share as a bundle and keeps the original paths, because Myobu stores only base names. It also lets the loader detect corrupted or changed files.
- **The attached files.** Duplicate base names get upload names like `index (2).ts`.

## Limits and known gaps (v0.1, functionality first)

- **No encryption.** Anyone with a code can read the share until it expires. Don't share secrets.
- **No client-side rate limiting.** The backend allows 10 new shares per hour per IP, and the tools report a 429 clearly. All users of the hosted server share its one IP, so they share that limit too.
- **No one-time option for file shares or bundles.** The backend deletes a one-time files share at the first file download.
- **Codes are not guaranteed unique** on the backend. With 32^6 possible codes, a collision is unlikely.
- **Received files never overwrite existing ones.** A name that already exists gets a ` (2)` suffix.
