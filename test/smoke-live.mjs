// Live smoke test against a real Myobu backend (default: production).
// Creates 3 shares (text, files, context bundle), reads each back through the
// MCP server, then deletes all three. Uses a temp ledger and work folder.
//   npm run smoke                       # production
//   MYOBU_API_BASE=http://localhost:8000 npm run smoke

import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { Client } from '@modelcontextprotocol/client';
import { StdioClientTransport, getDefaultEnvironment } from '@modelcontextprotocol/client/stdio';

const here = dirname(fileURLToPath(import.meta.url));
const work = mkdtempSync(join(tmpdir(), 'myobu-smoke-'));
const env = { MYOBU_MCP_HOME: join(work, '.myobu-home'), ...(process.env.MYOBU_API_BASE ? { MYOBU_API_BASE: process.env.MYOBU_API_BASE } : {}) };

let failures = 0;
const check = (cond, label, extra = '') => {
  console.log(`${cond ? 'PASS' : 'FAIL'}  ${label}${!cond && extra ? `\n      ${extra.split('\n').join('\n      ')}` : ''}`);
  if (!cond) failures++;
};

const client = new Client({ name: 'myobu-smoke', version: '0.1.0' });
await client.connect(
  new StdioClientTransport({ command: process.execPath, args: [join(here, '..', 'server.mjs')], cwd: work, env: { ...getDefaultEnvironment(), ...env }, stderr: 'inherit' }),
);
const call = async (name, args = {}) => {
  const r = await client.callTool({ name, arguments: args });
  return { text: r.content?.[0]?.text ?? '', isError: !!r.isError };
};
const codeOf = (t) => t.match(/Code: (\S+)/)?.[1];
const codes = [];

console.log(`Backend: ${process.env.MYOBU_API_BASE || 'https://myobu.pred8ar.in'}\n`);
writeFileSync(join(work, 'smoke.md'), `# Myobu MCP smoke test\n${new Date().toISOString()}\n`);
writeFileSync(join(work, 'data.json'), JSON.stringify({ smoke: true, n: 42 }));

try {
  const t = await call('myobu_send_text', { content: 'myobu-mcp smoke test text', expires_in: 3600 });
  codes.push(codeOf(t.text));
  check(!t.isError, 'send_text', t.text);
  const tr = await call('myobu_receive', { code_or_url: codes.at(-1) });
  check(tr.text.includes('myobu-mcp smoke test text'), 'receive text', tr.text);

  const f = await call('myobu_send_files', { paths: ['smoke.md', 'data.json'], expires_in: 3600 });
  codes.push(codeOf(f.text));
  check(!f.isError, 'send_files (init -> PUT to storage -> confirm)', f.text);
  const fr = await call('myobu_receive', { code_or_url: codes.at(-1), dest_dir: 'got-files' });
  check(fr.text.includes('Downloaded 2 file(s)'), 'receive files', fr.text);

  const c = await call('myobu_save_context', {
    title: 'Myobu MCP smoke test',
    context_markdown: '## Goal\nCheck the live round-trip.\n\n## Next steps\n1. Delete this bundle.',
    files: ['smoke.md', 'data.json'],
    expires_in: 3600,
  });
  codes.push(codeOf(c.text));
  check(!c.isError, 'save_context', c.text);
  const cl = await call('myobu_load_context', { code: codes.at(-1), dest_dir: 'got-ctx' });
  check(cl.text.includes('All checksums verified.') && cl.text.includes('Check the live round-trip.'), 'load_context, checksums verified', cl.text);
} finally {
  for (const code of codes.filter(Boolean)) {
    const d = await call('myobu_delete', { code_or_share_id: code });
    check(!d.isError, `delete ${code}`, d.text);
  }
  await client.close();
}

console.log(`\n${failures ? `${failures} FAILED` : 'all passed'}  (work dir: ${work})`);
process.exit(failures ? 1 : 0);
