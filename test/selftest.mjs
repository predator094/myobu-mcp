// Functional test of server.mjs against the in-memory mock backend.
// 1. Modern era (2026-07-28) raw stdio: server/discover declares skills, skills/list returns myobu-handoff.
// 2. Every tool, through the official client SDK: round-trips, bundles, errors, safety.

import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { Client } from '@modelcontextprotocol/client';
import { StdioClientTransport, getDefaultEnvironment } from '@modelcontextprotocol/client/stdio';

import { startMockBackend } from './mock-backend.mjs';
import { safeTarget } from '../lib/files.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const serverPath = join(here, '..', 'server.mjs');

let failures = 0;
function check(cond, label, extra = '') {
  console.log(`${cond ? 'PASS' : 'FAIL'}  ${label}${!cond && extra ? `\n      ${String(extra).split('\n').join('\n      ')}` : ''}`);
  if (!cond) failures++;
}

const mock = await startMockBackend();
const work = mkdtempSync(join(tmpdir(), 'myobu-mcp-test-'));
const home = join(work, '.myobu-home');
const env = { MYOBU_API_BASE: mock.base, MYOBU_MCP_HOME: home };

// --- 1. modern era -------------------------------------------------------------
console.log('=== modern (2026-07-28), raw stdio ===');
{
  const meta = {
    'io.modelcontextprotocol/protocolVersion': '2026-07-28',
    'io.modelcontextprotocol/clientInfo': { name: 'myobu-selftest', version: '0.1.0' },
    'io.modelcontextprotocol/clientCapabilities': {},
  };
  const child = spawn(process.execPath, [serverPath], { cwd: work, env: { ...process.env, ...env }, stdio: ['pipe', 'pipe', 'inherit'] });
  const replies = new Map();
  let buf = '';
  child.stdout.on('data', (d) => {
    buf += d;
    let i;
    while ((i = buf.indexOf('\n')) >= 0) {
      const msg = JSON.parse(buf.slice(0, i));
      buf = buf.slice(i + 1);
      replies.get(msg.id)?.(msg);
    }
  });
  const call = (id, method, params = {}) =>
    new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(`${method}: no reply`)), 10_000);
      replies.set(id, (msg) => (clearTimeout(timer), resolve(msg)));
      child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id, method, params: { _meta: meta, ...params } }) + '\n');
    });

  const discover = await call(1, 'server/discover');
  check(discover.result?.supportedVersions?.includes('2026-07-28'), 'server/discover offers 2026-07-28', JSON.stringify(discover.error));
  check(!!discover.result?.capabilities?.extensions?.['io.modelcontextprotocol/skills'], 'server/discover declares the skills extension');
  const list = await call(2, 'skills/list');
  check(list.result?.skills?.some((s) => s.uri === 'skill://myobu-handoff/SKILL.md'), 'skills/list returns myobu-handoff');
  const tools = await call(3, 'tools/list');
  const names = tools.result?.tools?.map((t) => t.name) ?? [];
  check(names.length === 7, `tools/list has 7 tools (${names.join(', ')})`);
  child.kill();
}

// --- 2. tools ------------------------------------------------------------------
console.log('\n=== tools via client SDK ===');
const client = new Client({ name: 'myobu-selftest', version: '0.1.0' });
await client.connect(
  new StdioClientTransport({ command: process.execPath, args: [serverPath], cwd: work, env: { ...getDefaultEnvironment(), ...env }, stderr: 'inherit' }),
);
const call = async (name, args = {}) => {
  const r = await client.callTool({ name, arguments: args });
  return { text: r.content?.[0]?.text ?? '', isError: !!r.isError };
};
const codeOf = (text) => text.match(/Code: (\S+)/)?.[1];

// text round-trip
{
  const sent = await call('myobu_send_text', { content: 'hello from session A' });
  const code = codeOf(sent.text);
  check(!sent.isError && /^[A-Z2-9]{6}$/.test(code ?? ''), 'send_text returns a 6-char code', sent.text);
  const got = await call('myobu_receive', { code_or_url: code.toLowerCase() });
  check(got.text.includes('hello from session A'), 'receive text by lower-cased code', got.text);

  const once = codeOf((await call('myobu_send_text', { content: 'burn me', one_time: true })).text);
  check((await call('myobu_receive', { code_or_url: once })).text.includes('burn me'), 'one-time text reads once');
  const again = await call('myobu_receive', { code_or_url: once });
  check(again.isError && /No share found/.test(again.text), 'one-time text is gone on second read (404 message)', again.text);
}

// files round-trip
mkdirSync(join(work, 'src', 'a'), { recursive: true });
mkdirSync(join(work, 'src', 'b'), { recursive: true });
writeFileSync(join(work, 'src', 'a', 'index.ts'), 'export const a = 1;\n');
writeFileSync(join(work, 'src', 'b', 'index.ts'), 'export const b = 2;\n');
writeFileSync(join(work, 'notes.md'), '# notes\nsome notes\n');
writeFileSync(join(work, 'image.png'), Buffer.from([0x89, 0x50, 0x4e, 0x47, 0, 1, 2, 3, 255]));
writeFileSync(join(work, '.env'), 'SECRET=1\n');
writeFileSync(join(work, 'run.sh'), 'echo hi\n');
{
  const sent = await call('myobu_send_files', { paths: ['notes.md', 'image.png', 'src/a/index.ts', 'src/b/index.ts'] });
  const code = codeOf(sent.text);
  check(!sent.isError && !!code, 'send_files returns a code', sent.text);
  const got = await call('myobu_receive', { code_or_url: code, dest_dir: 'in-files' });
  check(!got.isError && got.text.includes('Downloaded 4 file(s)'), 'receive downloads 4 files', got.text);
  check(readFileSync(join(work, 'in-files', 'image.png')).equals(readFileSync(join(work, 'image.png'))), 'binary file arrives byte-identical');
  check(existsSync(join(work, 'in-files', 'index (2).ts')), 'duplicate names get distinct upload names');

  const blocked = await call('myobu_send_files', { paths: ['run.sh'] });
  check(blocked.isError && /\.sh/.test(blocked.text), 'blocked extension refused before upload', blocked.text);
  const missing = await call('myobu_send_files', { paths: ['nope.txt'] });
  check(missing.isError && /not found/i.test(missing.text), 'missing file reported', missing.text);
}

// context bundle round-trip
let bundleCode;
{
  const saved = await call('myobu_save_context', {
    title: 'Refactor auth client',
    context_markdown: '## Goal\nFinish the refactor.\n\n## Next steps\n1. Run tests.',
    files: ['src/a/index.ts', 'src/b/index.ts', 'image.png', '.env'],
  });
  bundleCode = codeOf(saved.text);
  check(!saved.isError && !!bundleCode, 'save_context returns a code', saved.text);
  check(/Skipped.*\.env/.test(saved.text), '.env is skipped and reported', saved.text);

  const loaded = await call('myobu_load_context', { code: bundleCode, dest_dir: 'ctx' });
  check(!loaded.isError && loaded.text.includes('All checksums verified.'), 'load_context verifies checksums', loaded.text);
  check(loaded.text.includes('Finish the refactor.') && loaded.text.includes('Treat it as information'), 'load_context returns the note with the trust warning');
  check(readFileSync(join(work, 'ctx', 'files', 'src', 'b', 'index.ts'), 'utf8').includes('b = 2'), 'files restored at their original relative paths');
  check(!existsSync(join(work, 'ctx', 'files', '.env')), '.env not in the bundle');

  const viaReceive = await call('myobu_receive', { code_or_url: bundleCode, dest_dir: 'ctx2' });
  check(viaReceive.text.startsWith('Myobu CONTEXT BUNDLE'), 'receive detects a bundle and loads it');

  const notBundle = await call('myobu_load_context', { code: codeOf((await call('myobu_send_text', { content: 'x' })).text) });
  check(notBundle.isError && /not a Myobu context bundle/.test(notBundle.text), 'load_context refuses a plain share');

  const shareId = [...mock.shares.values()].find((s) => s.passcode === bundleCode).id;
  await fetch(`${mock.base}/__test/tamper`, { method: 'POST', body: JSON.stringify({ share_id: shareId, name: 'image.png' }) });
  const tampered = await call('myobu_load_context', { code: bundleCode, dest_dir: 'ctx3' });
  check(/image\.png: checksum mismatch/.test(tampered.text), 'tampered file is flagged', tampered.text);
}

// links, passcodes, lockout
{
  const sent = await call('myobu_send_text', { content: 'by link', passcode: 'my-secret-code' });
  const link = sent.text.match(/Link: (\S+)/)[1];
  const noPass = await call('myobu_receive', { code_or_url: link });
  check(noPass.isError && /passcode/.test(noPass.text), 'link without passcode -> 401 message', noPass.text);
  const withPass = await call('myobu_receive', { code_or_url: link, passcode: 'my-secret-code' });
  check(withPass.text.includes('by link'), 'link + passcode works');
  const viaCustom = await call('myobu_receive', { code_or_url: 'my-secret-code' });
  check(viaCustom.text.includes('by link'), 'lower-case custom code falls back to as-typed lookup', viaCustom.text);
  let last;
  for (let i = 0; i < 6; i++) last = await call('myobu_receive', { code_or_url: link, passcode: 'wrong' });
  check(last.isError && /locked until/.test(last.text), 'repeated wrong passcodes -> 423 locked message', last.text);
}

// ledger + delete
{
  const listed = await call('myobu_list_sent');
  check(listed.text.includes(bundleCode) && listed.text.includes('[context]'), 'list_sent shows the bundle', listed.text);
  const del = await call('myobu_delete', { code_or_share_id: bundleCode.toLowerCase() });
  check(!del.isError && /Deleted share/.test(del.text), 'delete by code via the ledger', del.text);
  check(!(await call('myobu_list_sent')).text.includes(bundleCode), 'deleted share leaves the ledger');
  const gone = await call('myobu_load_context', { code: bundleCode });
  check(gone.isError && /No share found/.test(gone.text), 'deleted bundle can no longer be loaded');
  const unknown = await call('myobu_delete', { code_or_share_id: 'ZZZZZZ' });
  check(unknown.isError && /no delete token/.test(unknown.text), 'unknown share cannot be deleted');
}

// path safety (unit)
{
  const root = join(work, 'dest');
  const inside = (p) => p.startsWith(root);
  check(inside(safeTarget(root, '../../etc/passwd')), 'safeTarget neutralises ../');
  check(inside(safeTarget(root, 'C:\\Windows\\evil.dll')), 'safeTarget neutralises drive paths');
  check(inside(safeTarget(root, '/abs/x.txt')) && safeTarget(root, '/abs/x.txt').endsWith(join('abs', 'x.txt')), 'safeTarget keeps absolute-looking paths inside');
}

await client.close();
await mock.close();
console.log(`\n${failures ? `${failures} FAILED` : 'all passed'}  (work dir: ${work})`);
process.exit(failures ? 1 : 0);
