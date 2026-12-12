"""Context bundles (port of the bundle half of lib/files.mjs).

The bundle format is the same as the Node server's (myobu-context/1), so a context
saved by one server loads in the other. The difference: a remote server cannot see
the user's disk, so files arrive as content and leave as content, never as paths.
"""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

BUNDLE_FORMAT = "myobu-context/1"
CONTEXT_NAME = "myobu-context.md"
MANIFEST_NAME = "myobu-manifest.json"
MAX_TOTAL_BYTES = 100 * 1024 * 1024
MAX_FILES = 100

# Same list as backend/src/schemas.py; the server would reject these anyway.
BLOCKED_EXT = {".exe", ".bat", ".sh", ".msi", ".cmd", ".ps1", ".vbs", ".scr", ".pif", ".com", ".jar", ".app", ".deb", ".rpm", ".dmg"}

# File names that usually hold credentials. Context bundles never carry them.
SECRET_PATTERNS = [
    re.compile(p, re.I)
    for p in (r"^\.env(\..*)?$", r"\.pem$", r"\.key$", r"\.p12$", r"\.pfx$", r"^id_(rsa|dsa|ecdsa|ed25519)", r"^credentials", r"^\.npmrc$", r"^\.netrc$")
]

MIME = {
    ".txt": "text/plain", ".md": "text/markdown", ".json": "application/json", ".csv": "text/csv",
    ".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".mjs": "text/javascript",
    ".ts": "text/plain", ".tsx": "text/plain", ".jsx": "text/plain", ".py": "text/x-python",
    ".yaml": "text/yaml", ".yml": "text/yaml", ".xml": "application/xml", ".svg": "image/svg+xml",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
    ".pdf": "application/pdf", ".zip": "application/zip",
}  # fmt: skip


class FileProblem(Exception):
    pass


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _ext(name: str) -> str:
    return posixpath.splitext(name)[1].lower()


def mime_of(name: str) -> str:
    return MIME.get(_ext(name), "application/octet-stream")


def looks_secret(name: str) -> bool:
    base = posixpath.basename(name)
    return any(p.search(base) for p in SECRET_PATTERNS)


def clean_path(path: str) -> str:
    """A display path for the manifest: forward slashes, no drive, no leading '/' or '.' parts."""
    parts = [p for p in re.sub(r"^[a-zA-Z]:", "", path.replace("\\", "/")).split("/") if p and p != "."]
    return "/".join(parts)


@dataclass
class BundleFile:
    name: str  # upload name, unique within the share
    original_path: str
    data: bytes
    mime: str


@dataclass
class PlannedFile:
    index: int  # position in the input list
    name: str  # upload name, unique within the share
    original_path: str
    size: int
    mime: str


def plan_files(items: list[tuple[str, int]], reserved: int = 0, max_files: int = MAX_FILES - 2) -> tuple[list[PlannedFile], list[str]]:
    """Check (path, size) pairs and give each a unique upload name. Returns (files, skipped paths).

    Needs only names and sizes, so it serves both inline sends and direct uploads, where the
    bytes never reach this server. The bundle file names are always taken, so a plain share
    can never pass for a context bundle.
    """
    files: list[PlannedFile] = []
    skipped: list[str] = []
    taken = {CONTEXT_NAME.lower(), MANIFEST_NAME.lower()}
    total = reserved
    for index, (path, size) in enumerate(items):
        rel = clean_path(path)
        name = posixpath.basename(rel)
        if not name or name == "..":
            raise FileProblem(f"Not a usable file path: {path!r}")
        if looks_secret(name):
            skipped.append(path)
            continue
        if _ext(name) in BLOCKED_EXT:
            raise FileProblem(f"Myobu does not accept {_ext(name)} files: {path}")
        if size <= 0:
            raise FileProblem(f"File is empty (Myobu rejects empty files): {path}")
        total += size
        if total > MAX_TOTAL_BYTES:
            raise FileProblem("Files exceed the 100 MB limit per share.")
        stem, ext = posixpath.splitext(name)
        unique, n = name, 2
        while unique.lower() in taken:
            unique, n = f"{stem} ({n}){ext}", n + 1
        taken.add(unique.lower())
        files.append(PlannedFile(index, unique, rel, size, mime_of(name)))
    if len(files) > max_files:
        raise FileProblem(f"At most {max_files} files per share.")
    return files, skipped


def prepare_files(items: list[tuple[str, bytes]], reserved: int = 0, max_files: int = MAX_FILES - 2) -> tuple[list[BundleFile], list[str]]:
    """plan_files for (path, bytes) pairs. Returns (files with their bytes, skipped paths)."""
    planned, skipped = plan_files([(path, len(data)) for path, data in items], reserved, max_files)
    return [BundleFile(p.name, p.original_path, items[p.index][1], p.mime) for p in planned], skipped


def build_bundle(title: str, markdown: str, files: list[BundleFile]) -> list[BundleFile]:
    """The note and manifest, followed by the attached files: everything to upload, in order."""
    created = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    context = (
        f"---\ntitle: {json.dumps(title)}\ncreated_at: {created}\nsource: myobu-remote\nformat: {BUNDLE_FORMAT}\n---\n\n"
        f"{markdown.strip()}\n"
    ).encode("utf-8")
    manifest = {
        "format": BUNDLE_FORMAT,
        "title": title,
        "created_at": created,
        "context": CONTEXT_NAME,
        "context_sha256": sha256(context),
        "files": [{"name": f.name, "original_path": f.original_path, "size": len(f.data), "sha256": sha256(f.data)} for f in files],
    }
    return [
        BundleFile(CONTEXT_NAME, CONTEXT_NAME, context, "text/markdown"),
        BundleFile(MANIFEST_NAME, MANIFEST_NAME, json.dumps(manifest, indent=2).encode("utf-8"), "application/json"),
        *files,
    ]


def parse_manifest(data: bytes) -> dict[str, Any]:
    try:
        m = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        raise FileProblem("The bundle manifest is not valid JSON.") from err
    if not isinstance(m, dict) or m.get("format") != BUNDLE_FORMAT:
        fmt = m.get("format", "missing") if isinstance(m, dict) else "missing"
        raise FileProblem(f"Unknown bundle format: {fmt} (this server reads {BUNDLE_FORMAT}).")
    if not isinstance(m.get("files"), list):
        raise FileProblem("The bundle manifest has no file list.")
    return m
