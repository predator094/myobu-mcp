# Share card for myobu_send_files (MCP Apps)

## Why

After `myobu_send_files`, the chat shows a block of text: code, link, expiry, share id,
delete token. The Myobu web app shows the same facts as a clear card (`SentView.tsx` in
HTH_v2). We want that card inside the chat, through MCP Apps, starting with one tool to
learn how MCP Apps works before doing more.

## Goals

- `myobu_send_files` shows a card in hosts that support MCP Apps.
- The card shows: status ("Delivered · fades in …"), the code large with Copy, the link
  with Copy, the files in the share (name, size), and the delete details.
- A Delete button on the card revokes the share (with an inline "are you sure"), by
  calling the existing `myobu_delete` tool through the host.
- It looks like the Myobu web app: same colours, paper card, fonts, buttons.
- Testable locally, with nothing hosted.

## Non-goals

- Cards for the other five tools (receive card comes later, if this one works out).
- A list of all shares sent (the remote server keeps no history).
- Hosting the server publicly.

## Anti-goals

- Clients without MCP Apps must get exactly today's text result.
- The delete token must not become easier to leak than it is today: it is already in the
  text result; on the card it is hidden until "Show" is pressed.

## Approaches considered (testing)

- **A. Official ext-apps example host** (picked for building): a reference host page from
  the MCP Apps project, run locally against `localhost:8000/mcp`. Follows the real
  protocol, so a card that works here should work in Claude.
- **B. Claude Desktop via `npx mcp-remote http://localhost:8000/mcp`** (picked as the final
  check): the real chat experience, but slow to iterate and hard to debug.
- **C. Our own test page** (rejected): we would write the host side of the protocol too,
  so a bug there could hide a bug in the card.

## Design

- **Server.** `myobu_send_files` moves from `mcp.tool` to the SDK's `Apps.tool(resource_uri=
  "ui://myobu/share-card.html")`, keeping its name, schema and description. It returns the
  same text as today plus structured content: `code, url, expires_at, share_id,
  delete_token, files[{name, size}], skipped[]`. The `Apps` extension is added to
  `MCPServer(extensions=[...])` next to `Skills`.
- **Card.** One self-contained HTML file (`myobu_remote/assets/share-card.html`), plain CSS
  and a little JavaScript, no build step. It ports the look of `SentView.tsx` and `ui.tsx`:
  the theme colour variables, washi paper card, `StatusPill`, code block, `CopyButton`,
  `FileRow`, the dashed recall-token box, `danger` button. Light host theme maps to Myobu
  "day", dark to "night". Fonts: Fredoka and Nunito from Google Fonts, allowed in the
  resource's CSP, falling back to system fonts.
- **Card behaviour.** It reads the tool result the host sends it and renders it. Copy uses
  the clipboard (permission requested; falls back to selecting the text). "Open on Myobu"
  asks the host to open the link. Delete asks to confirm, calls `myobu_delete`, then
  shows "Deleted" or the error.
- **Expiry** shows as relative time ("fades in 23 h"), computed in the card.

## Left to the builder

- Exact JSON-RPC messages between card and host: follow the ext-apps spec and the example
  host.
- Whether to hand-write the small card-to-host bridge or vendor the ext-apps client
  library: prefer hand-written if it stays small and matches the spec.
- Tests: structured content shape, the tool's `_meta.ui.resourceUri`, the `ui://`
  resource served as `text/html;profile=mcp-app`, text result unchanged.
