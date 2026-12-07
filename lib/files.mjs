// Local file handling: reading files to send, building and checking context
// bundles, and writing downloads without escaping the destination folder.

import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { basename, dirname, extname, isAbsolute, join, relative, resolve, sep } from 'node:path';

export const MAX_TOTAL_BYTES = 100 * 1024 * 1024;
export const MAX_FILES = 100;

// Same list as backend/src/schemas.py; the server would reject these anyway.
const BLOCKED_EXT = new Set(['.exe', '.bat', '.sh', '.msi', '.cmd', '.ps1', '.vbs', '.scr', '.pif', '.com', '.jar', '.app', '.deb', '.rpm', '.dmg']);

// File names that usually hold credentials. Context bundles never carry them.
const SECRET_PATTERNS = [/^\.env(\..*)?$/i, /\.pem$/i, /\.key$/i, /\.p12$/i, /\.pfx$/i, /^id_(rsa|dsa|ecdsa|ed25519)/i, /^credentials/i, /^\.npmrc$/i, /^\.netrc$/i];

const MIME = {
  '.txt': 'text/plain', '.md': 'text/markdown', '.json': 'application/json', '.csv': 'text/csv',
  '.html': 'text/html', '.css': 'text/css', '.js': 'text/javascript', '.mjs': 'text/javascript',
  '.ts': 'text/plain', '.tsx': 'text/plain', '.jsx': 'text/plain', '.py': 'text/x-python',
  '.yaml': 'text/yaml', '.yml': 'text/yaml', '.xml': 'application/xml', '.svg': 'image/svg+xml',
  '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.webp': 'image/webp',
  '.pdf': 'application/pdf', '.zip': 'application/zip',
};

export const sha256 = (bytes) => createHash('sha256').update(bytes).digest('hex');
export const mimeOf = (name) => MIME[extname(name).toLowerCase()] ?? 'application/octet-stream';
export const isBlocked = (name) => BLOCKED_EXT.has(extname(name).toLowerCase());
export const looksSecret = (name) => SECRET_PATTERNS.some((re) => re.test(basename(name)));

export class FileProblem extends Error {}

/**
 * Read local files for upload. Returns { files: [{ name, path, rel, bytes, mime }], skipped: [{ path, reason }] }.
 * Missing or blocked files are errors (the user named them); secret-looking
 * files are skipped and reported when skipSecrets is set.
 */
export function readLocalFiles(paths, { cwd = process.cwd(), skipSecrets = false, reserved = 0 } = {}) {
  const files = [];
  const skipped = [];
  let total = reserved;
  for (const p of paths) {
    const abs = resolve(cwd, p);
    if (!existsSync(abs)) throw new FileProblem(`File not found: ${p}`);
    const st = statSync(abs);
    if (!st.isFile()) throw new FileProblem(`Not a file (folders are not supported, list the files instead): ${p}`);
    const name = basename(abs);
    if (skipSecrets && looksSecret(name)) {
      skipped.push({ path: p, reason: 'looks like a secrets file' });
      continue;
    }
    if (isBlocked(name)) throw new FileProblem(`Myobu does not accept ${extname(name)} files: ${p}`);
    if (st.size === 0) throw new FileProblem(`File is empty (Myobu rejects empty files): ${p}`);
    total += st.size;
    if (total > MAX_TOTAL_BYTES) throw new FileProblem('Files exceed the 100 MB limit per share.');
    const rel = relative(cwd, abs);
    files.push({ name, path: abs, rel: rel.startsWith('..') || isAbsolute(rel) ? name : rel.split(sep).join('/'), bytes: readFileSync(abs), mime: mimeOf(name) });
  }
  if (files.length > MAX_FILES) throw new FileProblem(`At most ${MAX_FILES} files per share.`);
  return { files, skipped };
}

/** Give each file a distinct upload name: a.ts, a (2).ts, ... */
export function dedupeNames(files, taken = new Set()) {
  for (const f of files) {
    let name = f.name;
    const ext = extname(name);
    const stem = name.slice(0, name.length - ext.length);
    for (let n = 2; taken.has(name.toLowerCase()); n++) name = `${stem} (${n})${ext}`;
    taken.add(name.toLowerCase());
    f.name = name;
  }
  return files;
}

/**
 * Turn an untrusted relative path into a path inside destDir. Drops drive
 * letters, leading slashes and "." parts; any ".." falls back to the base name.
 */
export function safeTarget(destDir, untrusted) {
  const root = resolve(destDir);
  const parts = String(untrusted).replace(/\\/g, '/').replace(/^[a-zA-Z]:/, '').split('/').filter((s) => s && s !== '.');
  const clean = parts.includes('..') || parts.length === 0 ? [basename(parts.at(-1) || 'file').replace(/^\.\.$/, 'file')] : parts;
  const target = resolve(root, ...clean);
  if (target !== root && !target.startsWith(root + sep)) return resolve(root, 'file');
  return target;
}

/** Write without overwriting: name.ext, name (2).ext, ... Returns the path used. */
export function writeUnique(target, bytes) {
  mkdirSync(dirname(target), { recursive: true });
  const ext = extname(target);
  const stem = target.slice(0, target.length - ext.length);
  let out = target;
  for (let n = 2; existsSync(out); n++) out = `${stem} (${n})${ext}`;
  writeFileSync(out, bytes, { flag: 'wx' });
  return out;
}

export function defaultDest(label) {
  return join(process.cwd(), 'myobu-received', String(label).replace(/[^A-Za-z0-9_-]/g, '_'));
}

// --- context bundles ---------------------------------------------------------

export const BUNDLE_FORMAT = 'myobu-context/1';
export const CONTEXT_NAME = 'myobu-context.md';
export const MANIFEST_NAME = 'myobu-manifest.json';

const yamlString = (s) => JSON.stringify(String(s));

/** Build the two bundle files around the attached files (names already deduped). */
export function buildBundle({ title, markdown, files, cwd = process.cwd() }) {
  const created = new Date().toISOString();
  const context = Buffer.from(
    `---\ntitle: ${yamlString(title)}\ncreated_at: ${created}\nsource_cwd: ${yamlString(cwd)}\nformat: ${BUNDLE_FORMAT}\n---\n\n${markdown.trim()}\n`,
    'utf8',
  );
  const manifest = {
    format: BUNDLE_FORMAT,
    title,
    created_at: created,
    context: CONTEXT_NAME,
    context_sha256: sha256(context),
    files: files.map((f) => ({ name: f.name, original_path: f.rel, size: f.bytes.length, sha256: sha256(f.bytes) })),
  };
  return [
    { name: CONTEXT_NAME, bytes: context, mime: 'text/markdown' },
    { name: MANIFEST_NAME, bytes: Buffer.from(JSON.stringify(manifest, null, 2), 'utf8'), mime: 'application/json' },
    ...files.map((f) => ({ name: f.name, bytes: f.bytes, mime: f.mime })),
  ];
}

export function parseManifest(bytes) {
  let m;
  try {
    m = JSON.parse(bytes.toString('utf8'));
  } catch {
    throw new FileProblem('The bundle manifest is not valid JSON.');
  }
  if (m?.format !== BUNDLE_FORMAT) throw new FileProblem(`Unknown bundle format: ${m?.format ?? 'missing'} (this server reads ${BUNDLE_FORMAT}).`);
  if (!Array.isArray(m.files)) throw new FileProblem('The bundle manifest has no file list.');
  return m;
}
