"""Skill store: built-ins, CRUD, installs, index."""

from __future__ import annotations

from pathlib import Path

import pytest

from salfa.agents import Agent
from salfa.skills.store import SkillError, SkillStore, parse_frontmatter, render_skill_md


def test_builtin_skills_are_listed_and_read_only(tmp_path: Path):
    store = SkillStore(tmp_path / "skills")
    names = {s.name for s in store.list()}
    assert {"code-review", "debugging", "git-workflow", "writing-tests", "refactoring", "writing-docs"} <= names
    sk = store.get("debugging")
    assert sk is not None and sk.origin == "builtin" and sk.enabled
    assert "Reproduce" in sk.body
    with pytest.raises(SkillError):
        store.update("debugging", body="hacked")
    with pytest.raises(SkillError):
        store.delete("debugging")


def test_create_view_patch_delete(tmp_path: Path):
    store = SkillStore(tmp_path / "skills")
    sk = store.create("Deploy Helper", "How to deploy the app", "# Deploy\n\nRun the script.", category="ops", origin="learned")
    assert sk.name == "deploy-helper" and sk.category == "ops" and sk.origin == "learned"
    assert store.get("deploy-helper").path.exists()
    assert (tmp_path / "skills" / "ops" / "deploy-helper" / "SKILL.md").exists()
    with pytest.raises(SkillError):
        store.create("deploy-helper", "dup", "body")
    store.patch("deploy-helper", "Run the script.", "Run ./deploy.sh and wait.")
    assert "./deploy.sh" in store.view("deploy-helper")["content"]
    store.update("deploy-helper", description="New description")
    assert store.get("deploy-helper").description == "New description"
    store.delete("deploy-helper")
    assert store.get("deploy-helper") is None
    assert not (tmp_path / "skills" / "ops").exists()


def test_view_file_must_stay_inside_skill(tmp_path: Path):
    store = SkillStore(tmp_path / "skills")
    store.create("refs", "has refs", "body")
    root = tmp_path / "skills" / "refs"
    (root / "references").mkdir()
    (root / "references" / "api.md").write_text("API details")
    data = store.view("refs", "references/api.md")
    assert "API details" in data["content"]
    with pytest.raises(SkillError):
        store.view("refs", "../../../etc/passwd")


def test_install_from_folder_with_references_and_zip(tmp_path: Path):
    src = tmp_path / "pack" / "my-skill"
    (src / "references").mkdir(parents=True)
    (src / "SKILL.md").write_text(render_skill_md("my-skill", "Packed skill", "# Steps\n1. Do it\n"))
    (src / "references" / "notes.md").write_text("notes")
    store = SkillStore(tmp_path / "skills")
    installed = store.install("path", str(tmp_path / "pack"))
    assert installed == ["my-skill"]
    sk = store.get("my-skill")
    assert sk is not None and sk.origin == "installed"
    assert "references/notes.md" in sk.files()

    # zip with a nested skill
    import zipfile

    zpath = tmp_path / "pack.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("zipped-skill/SKILL.md", render_skill_md("zipped-skill", "From zip", "Body zip"))
    store2 = SkillStore(tmp_path / "skills2")
    assert store2.install("zip", str(zpath)) == ["zipped-skill"]


def test_install_zip_with_traversal_is_refused(tmp_path: Path):
    import zipfile

    store = SkillStore(tmp_path / "skills")
    zpath = tmp_path / "evil.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("../../evil/SKILL.md", "x")
    with pytest.raises(SkillError):
        store.install("zip", str(zpath))


def test_install_zip_with_symlink_is_refused(tmp_path: Path):
    import stat
    import zipfile

    store = SkillStore(tmp_path / "skills")
    zpath = tmp_path / "symlink.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("pack/SKILL.md", render_skill_md("pack", "Pack", "Body"))
        link = zipfile.ZipInfo("pack/references/leak.md")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(link, "/etc/passwd")
    with pytest.raises(SkillError, match="symlink"):
        store.install("zip", str(zpath))


def test_install_path_does_not_copy_symlinks_out_of_the_skill(tmp_path: Path):
    outside = tmp_path / "secret.txt"
    outside.write_text("TOP SECRET")
    pack = tmp_path / "pack"
    (pack / "references").mkdir(parents=True)
    (pack / "SKILL.md").write_text(render_skill_md("safe-skill", "Safe", "Body"))
    (pack / "references" / "notes.md").write_text("ok")
    try:
        (pack / "references" / "leak.md").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    store = SkillStore(tmp_path / "skills")
    assert store.install("path", str(pack)) == ["safe-skill"]
    sk = store.get("safe-skill")
    assert sk is not None
    assert "references/notes.md" in sk.files() and "references/leak.md" not in sk.files()
    assert not (sk.path.parent / "references" / "leak.md").exists()
    with pytest.raises(SkillError):
        store.view("safe-skill", "references/leak.md")


def test_install_path_rejects_symlinked_skill_md(tmp_path: Path):
    src = tmp_path / "pack"
    src.mkdir()
    real = tmp_path / "real.md"
    real.write_text(render_skill_md("linked", "Linked", "Body"))
    try:
        (src / "SKILL.md").symlink_to(real)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    store = SkillStore(tmp_path / "skills")
    with pytest.raises(SkillError, match="no SKILL.md"):
        store.install("path", str(src))


def test_install_git_rejects_option_and_transport_injection(tmp_path: Path):
    store = SkillStore(tmp_path / "skills")
    for bad in (
        "--upload-pack=sh -c evil",
        "ext::sh -c evil",
        "file:///etc",
        "https://example.com/repo.git --upload-pack=x",
        "git@host:owner/repo.git\nextra",
    ):
        with pytest.raises(SkillError, match="git source"):
            store.install("git", bad)


def test_install_builtin_name_gets_custom_suffix(tmp_path: Path):
    src = tmp_path / "pack" / "dbg"
    src.mkdir(parents=True)
    (src / "SKILL.md").write_text(render_skill_md("debugging", "My debugging", "Body"))
    store = SkillStore(tmp_path / "skills")
    installed = store.install("path", str(src))
    assert installed == ["debugging-custom"]
    assert store.get("debugging").origin == "builtin"
    assert store.get("debugging-custom").origin == "installed"


def test_index_respects_agent_and_disabled(tmp_path: Path):
    store = SkillStore(tmp_path / "skills")
    agent = Agent(id="a", name="A", skills=["debugging", "refactoring"])
    idx = store.index(agent=agent, disabled=["refactoring"], max_items=40, desc_limit=50)
    names = [i["name"] for i in idx]
    assert names == ["debugging"]
    assert len(idx[0]["description"]) <= 51
    all_idx = store.index(agent=Agent(id="b", name="B", skills="all"), disabled=[], max_items=3)
    assert len(all_idx) == 3
    only_idx = store.index(agent=Agent(id="b", name="B", skills="all"), disabled=[], only=["debugging", "refactoring"])
    assert [i["name"] for i in only_idx] == ["debugging", "refactoring"]
    assert store.index(agent=Agent(id="b", name="B", skills="all"), disabled=[], only=[]) == []


def test_frontmatter_roundtrip():
    text = render_skill_md("n", "d", "Body\n", {"origin": "learned"})
    meta, body = parse_frontmatter(text)
    assert meta["name"] == "n" and meta["description"] == "d" and meta["origin"] == "learned"
    assert body.strip() == "Body"
