// Thin client for the Myobu share API (backend/src/routes/shares/handlers.py).
// Mirrors frontend/lib/api.ts and extension/lib/api.ts, but runs in Node and
// turns every failure into a MyobuError whose message a model can act on.

import { randomInt } from 'node:crypto';

export const API_BASE = (process.env.MYOBU_API_BASE || 'https://myobu.pred8ar.in').replace(/\/+$/, '');

// Unambiguous characters (no 0/O, 1/I/L), the same set the frontend and extension use.
const CODE_CHARS = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';

export function generateCode() {
  let code = '';
  for (let i = 0; i < 6; i++) code += CODE_CHARS[randomInt(CODE_CHARS.length)];
  return code;
}

export function normalizeCode(code) {
  return String(code).trim().toUpperCase();
}

// The backend sends naive UTC timestamps (no zone); make them explicit.
export function toUtcIso(ts) {
  if (!ts) return ts;
  return /[zZ]|[+-]\d\d:?\d\d$/.test(ts) ? ts : `${ts}Z`;
}

export class MyobuError extends Error {
  constructor(status, message, detail) {
    super(message);
    this.name = 'MyobuError';
    this.status = status;
    this.detail = detail;
  }
}

function explain(status, detail) {
  const raw = typeof detail === 'string' ? detail : JSON.stringify(detail);
  switch (status) {
    case 401:
      return 'This share needs a passcode, or the passcode given is wrong.';
    case 403:
      return 'The delete token was rejected, so this share was not deleted.';
    case 404:
      return 'No share found. The code may be wrong, or the share expired or was already used (one-time).';
    case 413:
      return 'Too large: a share can hold at most 100 MB in total.';
    case 422:
      return `The server rejected the request: ${raw}`;
    case 423: {
      const until = detail && typeof detail === 'object' ? detail.locked_until : undefined;
      return `Too many wrong passcodes; the share is locked${until ? ` until ${toUtcIso(until)}` : ' for a few minutes'}.`;
    }
    case 429:
      return 'The Myobu server rate limit was hit (for example 10 new shares per hour per IP). Wait and try again.';
    case 507:
      return 'Myobu storage is full right now. Try again later or send fewer/smaller files.';
    default:
      return `Myobu request failed (HTTP ${status}): ${raw}`;
  }
}

async function request(path, init = {}) {
  let res;
  try {
    res = await fetch(`${API_BASE}${path}`, init);
  } catch (err) {
    throw new MyobuError(0, `Could not reach the Myobu server at ${API_BASE}: ${err.cause?.code ?? err.message}`);
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({ detail: res.statusText }));
    throw new MyobuError(res.status, explain(res.status, body.detail), body.detail);
  }
  return res.status === 204 ? null : res.json();
}

const json = (body) => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
});

const passcodeHeaders = (passcode) => (passcode ? { 'X-Passcode': passcode } : {});

export async function createTextShare(content, { expiresIn, oneTime = false, passcode }) {
  const data = await request('/api/shares/text', json({ content, expires_in: expiresIn, passcode, one_time: oneTime }));
  return { shareId: data.share_id, deleteToken: data.delete_token, url: data.url, expiresAt: toUtcIso(data.expires_at) };
}

/** files: [{ name, mime, bytes: Buffer }] */
export async function createFilesShare(files, { expiresIn, passcode }) {
  const init = await request(
    '/api/shares/init',
    json({
      type: 'files',
      file_metadata: files.map((f) => ({ name: f.name, size: f.bytes.length, mime: f.mime })),
      expires_in: expiresIn,
      passcode,
      one_time: false,
    }),
  );

  await Promise.all(
    init.upload_urls.map(async (item, i) => {
      let res;
      try {
        res = await fetch(item.url, { method: 'PUT', headers: { 'Content-Type': files[i].mime }, body: files[i].bytes });
      } catch (err) {
        throw new MyobuError(0, `Upload of ${files[i].name} failed: ${err.cause?.code ?? err.message}`);
      }
      if (!res.ok) throw new MyobuError(res.status, `Upload of ${files[i].name} to storage failed (HTTP ${res.status}).`);
    }),
  );

  const confirm = await request(`/api/shares/${init.share_id}/confirm`, json({ file_ids: init.upload_urls.map((u) => u.file_id) }));
  return { shareId: init.share_id, deleteToken: init.delete_token, url: confirm.url, expiresAt: toUtcIso(confirm.expires_at) };
}

export async function lookupByCode(code) {
  const data = await request(`/api/shares/by-passcode/${encodeURIComponent(code)}`);
  return data.share_id;
}

export async function getMeta(shareId, passcode) {
  const meta = await request(`/api/shares/${encodeURIComponent(shareId)}`, { headers: passcodeHeaders(passcode) });
  return { ...meta, expires_at: toUtcIso(meta.expires_at) };
}

export async function getText(shareId, passcode) {
  const data = await request(`/api/shares/${encodeURIComponent(shareId)}/text`, { headers: passcodeHeaders(passcode) });
  return data.content;
}

export async function downloadFile(shareId, fileId, passcode) {
  const { url } = await request(`/api/shares/${encodeURIComponent(shareId)}/files/${fileId}/download-url`, {
    headers: passcodeHeaders(passcode),
  });
  let res;
  try {
    res = await fetch(url);
  } catch (err) {
    throw new MyobuError(0, `Download failed: ${err.cause?.code ?? err.message}`);
  }
  if (!res.ok) throw new MyobuError(res.status, `Download from storage failed (HTTP ${res.status}).`);
  return Buffer.from(await res.arrayBuffer());
}

export async function deleteShare(shareId, deleteToken) {
  await request(`/api/shares/${encodeURIComponent(shareId)}`, { method: 'DELETE', headers: { 'X-Delete-Token': deleteToken } });
}
