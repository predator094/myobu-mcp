import hashlib
from pathlib import Path

import pytest

from myobu_remote.skills_provider import SkillLoadError, load_skills

REPO_SKILLS = Path(__file__).resolve().parents[2] / "skills"


def write(path: Path, content: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8", newline="")


GOOD_SKILL_MD = "---\nname: demo\ndescription: A demo skill\n---\n\nHello.\n"


def test_loads_real_repo_skill():
    skills = load_skills(REPO_SKILLS)
    assert [s.name for s in skills] == ["myobu-handoff"]
    s = skills[0]
    assert s.skill.uri == "skill://myobu-handoff/SKILL.md"
    assert s.skill.frontmatter["name"] == "myobu-handoff"
    uris = {r.uri for r in s.skill.resources}
    assert uris == {
        "skill://myobu-handoff/SKILL.md",
        "skill://myobu-handoff/references/context-template.md",
        "skill://myobu-handoff/references/receiving.md",
    }
    assert not any("\\" in u for u in uris)  # Windows paths must not leak into URIs


def test_digest_and_size_match_text():
    s = load_skills(REPO_SKILLS)[0]
    manifest = {r.uri: r for r in s.skill.resources}
    for f in s.files:
        data = f.text.encode("utf-8")
        assert manifest[f.uri].digest == "sha256:" + hashlib.sha256(data).hexdigest()
        assert manifest[f.uri].size == len(data)


def test_missing_frontmatter_raises(tmp_path):
    write(tmp_path / "demo" / "SKILL.md", "no frontmatter here\n")
    with pytest.raises(SkillLoadError, match="SKILL.md"):
        load_skills(tmp_path)


def test_name_mismatch_raises(tmp_path):
    write(tmp_path / "a" / "SKILL.md", GOOD_SKILL_MD)  # frontmatter says name: demo
    with pytest.raises(SkillLoadError, match="name"):
        load_skills(tmp_path)


def test_non_utf8_file_raises(tmp_path):
    write(tmp_path / "demo" / "SKILL.md", GOOD_SKILL_MD)
    write(tmp_path / "demo" / "references" / "x.bin", b"\xff\xfe\x00")
    with pytest.raises(SkillLoadError, match="x.bin"):
        load_skills(tmp_path)


def test_folder_without_skill_md_ignored(tmp_path):
    write(tmp_path / "demo" / "SKILL.md", GOOD_SKILL_MD)
    write(tmp_path / "notes" / "readme.txt", "not a skill")
    assert [s.name for s in load_skills(tmp_path)] == ["demo"]
