"""Turn a folder of skills into what the MCP Skills extension serves.

A skill is a folder with a SKILL.md (YAML frontmatter: name, description) and any other
files. Over MCP (SEP-2640) each file gets a URI like
    skill://myobu-handoff/references/receiving.md
and the skill itself is described by a `Skill`: its SKILL.md URI, the frontmatter, and a
manifest of every file with a sha256 digest and byte size. The digest lets a client cache
files and notice when they change.

The Python SDK's `Skills` class only speaks the protocol; finding and hashing files is our
job, which is what this module does, once, at startup.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import yaml
from mcp.shared.skills import Skill, SkillResource

MIME_TYPES = {".md": "text/markdown", ".json": "application/json"}


class SkillLoadError(Exception):
    """A skill folder is broken. Raised at startup so a bad skill never gets served."""


@dataclass(frozen=True)
class SkillFile:
    uri: str
    rel_path: str  # always forward slashes, e.g. "references/receiving.md"
    text: str  # exactly what resources/read will return; the digest is computed from it
    mime_type: str


@dataclass(frozen=True)
class LoadedSkill:
    name: str
    skill: Skill  # what skills/list and skills/get return
    files: list[SkillFile]  # the contents, served as ordinary MCP resources


def load_skills(root: Path) -> list[LoadedSkill]:
    """Load every subfolder of `root` that has a SKILL.md, sorted by name."""
    skill_dirs = sorted(p for p in root.iterdir() if (p / "SKILL.md").is_file())
    return [_load_one(d) for d in skill_dirs]


def _load_one(skill_dir: Path) -> LoadedSkill:
    name = skill_dir.name
    files = [_read_file(name, skill_dir, p) for p in sorted(skill_dir.rglob("*")) if p.is_file()]

    skill_md = next(f for f in files if f.rel_path == "SKILL.md")
    frontmatter = _parse_frontmatter(skill_md.text, skill_dir / "SKILL.md")
    if frontmatter["name"] != name:
        raise SkillLoadError(
            f"{skill_dir / 'SKILL.md'}: frontmatter name {frontmatter['name']!r} must equal folder name {name!r}"
        )

    skill = Skill(
        uri=skill_md.uri,
        frontmatter=frontmatter,
        resources=[
            SkillResource(
                uri=f.uri,
                digest="sha256:" + hashlib.sha256(f.text.encode("utf-8")).hexdigest(),
                size=len(f.text.encode("utf-8")),
            )
            for f in files
        ],
    )
    return LoadedSkill(name=name, skill=skill, files=files)


def _read_file(name: str, skill_dir: Path, path: Path) -> SkillFile:
    rel_path = path.relative_to(skill_dir).as_posix()  # as_posix: "\" -> "/" on Windows
    try:
        text = path.read_bytes().decode("utf-8")  # bytes, so CRLF stays as-is and digests match
    except UnicodeDecodeError as e:
        raise SkillLoadError(f"{path}: not UTF-8 text (Step 0 serves text files only)") from e
    return SkillFile(
        uri=f"skill://{name}/{rel_path}",
        rel_path=rel_path,
        text=text,
        mime_type=MIME_TYPES.get(path.suffix, "text/plain"),
    )


def _parse_frontmatter(text: str, path: Path) -> dict:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise SkillLoadError(f"{path}: missing YAML frontmatter (must start with ---)")
    try:
        end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
    except StopIteration:
        raise SkillLoadError(f"{path}: frontmatter is not closed with ---") from None
    data = yaml.safe_load("\n".join(lines[1:end])) or {}
    if not isinstance(data, dict) or not data.get("name") or not data.get("description"):
        raise SkillLoadError(f"{path}: frontmatter needs name and description")
    return data
