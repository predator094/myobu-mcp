// Local record of shares sent from this machine. The backend returns a
// delete_token only once, at creation; keeping it here lets a later session
// list or delete what was sent. MYOBU_MCP_HOME overrides the folder (tests use it).

import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';

const dir = process.env.MYOBU_MCP_HOME || join(homedir(), '.myobu-mcp');
const file = join(dir, 'sent.json');

function load() {
  if (!existsSync(file)) return [];
  try {
    const data = JSON.parse(readFileSync(file, 'utf8'));
    return Array.isArray(data) ? data : [];
  } catch {
    return [];
  }
}

function save(entries) {
  mkdirSync(dir, { recursive: true });
  const tmp = `${file}.tmp`;
  writeFileSync(tmp, JSON.stringify(entries, null, 2));
  renameSync(tmp, file);
}

const isLive = (e) => !e.expires_at || Date.parse(e.expires_at) > Date.now();

/** entry: { code, share_id, delete_token, url, expires_at, kind, title } */
export function record(entry) {
  const entries = load().filter(isLive);
  entries.push({ ...entry, created_at: new Date().toISOString() });
  save(entries);
}

export function listLive() {
  return load().filter(isLive);
}

export function find(codeOrId) {
  const key = String(codeOrId).trim();
  return load().find((e) => e.share_id === key || e.code?.toUpperCase() === key.toUpperCase());
}

export function remove(shareId) {
  save(load().filter((e) => e.share_id !== shareId));
}

export const ledgerPath = file;
