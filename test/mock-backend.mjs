// In-memory stand-in for the Myobu share API (backend/src/routes/shares/handlers.py)
// plus the presigned storage URLs, so the MCP server can be tested without
// touching production. Behaviour copied from the backend: passcode = code,
// 5 wrong passcodes lock for 300 s, one-time burns on text read or first
// download URL, Content-Type must match the declared mime on upload.

import { randomBytes } from 'node:crypto';
import { createServer } from 'node:http';
import { extname } from 'node:path';

const BLOCKED = new Set(['.exe', '.bat', '.sh', '.msi', '.cmd', '.ps1', '.vbs', '.scr', '.pif', '.com', '.jar', '.app', '.deb', '.rpm', '.dmg']);
const id = (n) => randomBytes(n).toString('base64url').replace(/[-_]/g, 'x').slice(0, n);
const naiveUtc = (ms) => new Date(ms).toISOString().replace('Z', '');

export async function startMockBackend() {
  const shares = new Map(); // share_id -> share
  const blobs = new Map(); // storage key -> { bytes, mime }
  let nextFileId = 1;

  const server = createServer(async (req, res) => {
    const url = new URL(req.url, 'http://x');
    const chunks = [];
    for await (const c of req) chunks.push(c);
    const body = Buffer.concat(chunks);
    const send = (status, data) => {
      res.writeHead(status, { 'Content-Type': 'application/json' });
      res.end(data === undefined ? '' : JSON.stringify(data));
    };
    const parse = () => JSON.parse(body.toString('utf8') || '{}');
    const base = `http://127.0.0.1:${server.address().port}`;
    const live = (s) => s && s.status === 'active' && s.expires > Date.now() && !s.burned;

    function gate(s) {
      if (!live(s)) return send(404, { detail: 'Share not found or expired' }), false;
      if (s.lockedUntil > Date.now()) return send(423, { detail: { locked_until: naiveUtc(s.lockedUntil) } }), false;
      if (s.passcode && req.headers['x-passcode'] !== s.passcode) {
        s.fails += 1;
        if (s.fails >= 5) s.lockedUntil = Date.now() + 300_000;
        return send(401, { detail: { requires_passcode: true } }), false;
      }
      s.fails = 0;
      return true;
    }

    try {
      const p = url.pathname;
      let m;

      // storage (presigned URLs)
      if ((m = p.match(/^\/storage\/(.+)$/))) {
        const key = m[1];
        if (req.method === 'PUT') {
          const want = url.searchParams.get('ct');
          if (req.headers['content-type'] !== want) return send(403, { detail: 'SignatureDoesNotMatch' });
          blobs.set(key, { bytes: body, mime: want });
          return send(200, {});
        }
        const blob = blobs.get(key);
        if (!blob) return send(404, { detail: 'NoSuchKey' });
        res.writeHead(200, { 'Content-Type': blob.mime });
        return res.end(blob.bytes);
      }

      // test hooks
      if (p === '/__test/tamper' && req.method === 'POST') {
        const { share_id, name } = parse();
        const f = shares.get(share_id)?.files.find((x) => x.name === name);
        if (!f) return send(404, {});
        blobs.get(f.key).bytes = Buffer.from('tampered');
        return send(200, {});
      }
      if (p === '/__test/count') return send(200, { shares: shares.size });

      if (p === '/api/shares/text' && req.method === 'POST') {
        const b = parse();
        if (!b.content || b.content.length > 100_000 || !(b.expires_in > 0)) return send(422, { detail: 'invalid' });
        const s = { id: id(12), token: id(12), type: 'text', content: b.content, passcode: b.passcode, oneTime: !!b.one_time, status: 'active', expires: Date.now() + Math.min(b.expires_in, 2_592_000) * 1000, files: [], fails: 0, lockedUntil: 0 };
        shares.set(s.id, s);
        return send(201, { share_id: s.id, delete_token: s.token, url: `https://myobu.test/s/${s.id}`, expires_at: naiveUtc(s.expires) });
      }

      if (p === '/api/shares/init' && req.method === 'POST') {
        const b = parse();
        const meta = b.file_metadata ?? [];
        if (!meta.length || meta.length > 100) return send(422, { detail: 'file count' });
        for (const f of meta) {
          if (BLOCKED.has(extname(f.name).toLowerCase())) return send(422, { detail: [{ msg: `File type '${extname(f.name)}' is not allowed` }] });
          if (!(f.size > 0)) return send(422, { detail: 'size' });
        }
        if (meta.reduce((a, f) => a + f.size, 0) > 100 * 1024 * 1024) return send(413, { detail: 'too large' });
        const s = { id: id(12), token: id(12), type: 'files', passcode: b.passcode, oneTime: !!b.one_time, status: 'pending', expires: Date.now() + Math.min(b.expires_in, 2_592_000) * 1000, fails: 0, lockedUntil: 0, files: meta.map((f) => ({ file_id: nextFileId++, name: f.name, size: f.size, mime: f.mime, key: `${id(8)}/${encodeURIComponent(f.name)}` })) };
        shares.set(s.id, s);
        return send(201, {
          share_id: s.id,
          delete_token: s.token,
          upload_urls: s.files.map((f) => ({ file_id: f.file_id, url: `${base}/storage/${f.key}?ct=${encodeURIComponent(f.mime ?? 'application/octet-stream')}`, expires_in: 600 })),
        });
      }

      if ((m = p.match(/^\/api\/shares\/([^/]+)\/confirm$/)) && req.method === 'POST') {
        const s = shares.get(m[1]);
        if (!s || s.status !== 'pending') return send(404, { detail: 'not pending' });
        const ids = parse().file_ids ?? [];
        for (const f of s.files) {
          if (!ids.includes(f.file_id) || !blobs.has(f.key)) return send(422, { detail: 'files missing in storage' });
        }
        s.status = 'active';
        return send(200, { share_id: s.id, url: `https://myobu.test/s/${s.id}`, expires_at: naiveUtc(s.expires) });
      }

      if ((m = p.match(/^\/api\/shares\/by-passcode\/(.+)$/))) {
        const code = decodeURIComponent(m[1]);
        const s = [...shares.values()].find((x) => live(x) && x.passcode === code);
        return s ? send(200, { share_id: s.id, share_url: `https://myobu.test/s/${s.id}` }) : send(404, { detail: 'Share not found' });
      }

      if ((m = p.match(/^\/api\/shares\/([^/]+)\/text$/))) {
        const s = shares.get(m[1]);
        if (!gate(s)) return;
        if (s.type !== 'text') return send(404, { detail: 'not text' });
        if (s.oneTime) s.burned = true;
        return send(200, { content: s.content });
      }

      if ((m = p.match(/^\/api\/shares\/([^/]+)\/files\/(\d+)\/download-url$/))) {
        const s = shares.get(m[1]);
        if (!gate(s)) return;
        const f = s.files.find((x) => x.file_id === Number(m[2]));
        if (!f) return send(404, { detail: 'file not found' });
        if (s.oneTime) s.burned = true;
        return send(200, { url: `${base}/storage/${f.key}` });
      }

      if ((m = p.match(/^\/api\/shares\/([^/]+)$/))) {
        const s = shares.get(m[1]);
        if (req.method === 'DELETE') {
          if (!s) return send(404, { detail: 'not found' });
          if (req.headers['x-delete-token'] !== s.token) return send(403, { detail: 'bad token' });
          shares.delete(s.id);
          for (const f of s.files) blobs.delete(f.key);
          res.writeHead(204);
          return res.end();
        }
        if (!gate(s)) return;
        return send(200, {
          type: s.type,
          expires_at: naiveUtc(s.expires),
          requires_passcode: !!s.passcode,
          one_time: s.oneTime,
          files: s.files.map(({ file_id, name, size, mime }) => ({ file_id, name, size, mime })),
        });
      }

      send(404, { detail: 'Not Found' });
    } catch (err) {
      send(500, { detail: err.message });
    }
  });

  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  return { base: `http://127.0.0.1:${server.address().port}`, shares, close: () => new Promise((r) => server.close(r)) };
}
