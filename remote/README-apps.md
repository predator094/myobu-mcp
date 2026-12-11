# The Myobu share card (MCP Apps)

`myobu_send_files` comes with a card: in hosts that support MCP Apps it shows the code,
the link, the files, the recall token (hidden until "Show") and a Delete button, styled
like the Myobu web app. Other clients get the same text as before.

- Card: `myobu_remote/assets/share-card.html` (one file, no build step), served as
  `ui://myobu/share-card.html`. The server reads it at startup: restart after editing.
- The tool's text result is unchanged; the card reads its structured content
  (`code, url, expires_at, share_id, delete_token, files, skipped`).

## Try it locally (ext-apps basic-host)

Browser hosts call the server from a web page, so allow the host's origin:

```sh
cd remote
MYOBU_CORS_ORIGINS=http://localhost:8080 uv run python -m myobu_remote
```

In a separate folder (outside this repo):

```sh
git clone --depth 1 https://github.com/modelcontextprotocol/ext-apps
cp -r ext-apps/examples/basic-host basic-host && cd basic-host   # standalone, not the whole monorepo
npm install
INPUT=index.html npx vite build && INPUT=sandbox.html npx vite build
SERVERS='["http://localhost:8000/mcp"]' npx tsx serve.ts         # PowerShell: $env:SERVERS='[...]'; npx tsx serve.ts
```

Open http://localhost:8080, pick `myobu_send_files`, give it files such as
`{"files": [{"path": "notes.md", "text": "# hi"}], "expires_in": 3600}` and press Call Tool.
These are real shares on Myobu: delete them from the card when done.

## Claude Desktop

Add to `claude_desktop_config.json`, with the server running. On Windows it lives in
`%APPDATA%\Claude\` for the installer build, and in
`%LOCALAPPDATA%\Claude-Data\claude_<id>\` for the Microsoft Store build:

```json
{ "mcpServers": { "myobu-remote": { "command": "npx", "args": ["-y", "mcp-remote", "http://127.0.0.1:8000/mcp"] } } }
```

Restart Claude Desktop and ask it to send a small file via Myobu.

Fully quit Claude Desktop from the tray before reopening it.

## Where the card shows

| Host | Card |
|---|---|
| Claude Desktop, chat | Yes |
| Claude Desktop, Code tab | Yes |
| Claude Code in VS Code | No: the text result only |

If a local `myobu` server is also installed, its `myobu_send_files` has the same name and no card.
Ask for `myobu-remote` by name, or turn the local one off.
