import subprocess

import pytest

from aictx.setup import setup
from aictx.team_hooks import CONFIG


def git(repo, *args):
    return subprocess.check_output(
        ["git", "-c", "user.name=test", "-c", "user.email=t@example.org", *args],
        cwd=repo,
    )


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q")
    return tmp_path.resolve()


def status(repo):
    return git(repo, "status", "--porcelain", "-uall")


def test_clean_install_and_remove(repo):
    ignore = repo / ".git/info/exclude"
    ignore.write_bytes(b"# mine\r\n/AGENTS.md\r\n/build")
    result = setup(repo, list(CONFIG))
    assert len(result["excluded"]) == 8
    assert not status(repo) and not (repo / ".gitignore").exists()
    assert not git(repo, "add", "--dry-run", ".")
    assert not setup(repo)["git_exclude_changed"]
    setup(repo, remove=True)
    assert not status(repo)
    assert ignore.read_bytes() == b"# mine\r\n/AGENTS.md\r\n/build\n/.aictx/\n"
    assert (repo / ".aictx/state.json").exists()


def test_existing_settings_and_explicit_shared(repo):
    (repo / "AGENTS.md").write_text("Project rules\n")
    (repo / ".gitignore").write_bytes(b"dist/")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "base")
    (repo / ".mcp.json").write_text("{}")
    before = status(repo)
    result = setup(repo, ["codex", "claude"])
    assert set(result["skipped"]) == {"AGENTS.md", ".mcp.json"}
    assert status(repo) == before
    assert (repo / ".mcp.json").read_text() == "{}"
    assert (repo / ".gitignore").read_bytes() == b"dist/"
    assert (repo / "AGENTS.md").read_text() == "Project rules\n"
    assert not setup(repo, shared=True)["excluded"]
    assert b" M AGENTS.md" in status(repo) and b"?? .codex/hooks.json" in status(repo)
    assert b".aictx/" not in status(repo)
    with pytest.raises(ValueError, match="tracked"):
        setup(repo, remove=True)
    setup(repo, remove=True, shared=True)
    assert (repo / "AGENTS.md").read_text() == "Project rules\n"


def test_reject_tracked_private_state(repo):
    (repo / ".aictx").mkdir()
    (repo / ".aictx/state.json").write_text("{}")
    git(repo, "add", ".")
    with pytest.raises(ValueError, match="tracked"):
        setup(repo, ["codex"])
    assert not (repo / "AGENTS.md").exists()


def test_git_override_rolls_back(repo):
    (repo / ".gitignore").write_text("!AGENTS.md\n")
    original = (repo / ".git/info/exclude").read_bytes()
    with pytest.raises(ValueError, match="expose"):
        setup(repo, ["codex"])
    assert (repo / ".git/info/exclude").read_bytes() == original
    assert status(repo) == b"?? .gitignore\n"
    assert not (repo / ".aictx/assistant.json").exists()


def test_preserve_other_worktree(repo):
    git(repo, "commit", "--allow-empty", "-qm", "base")
    other = repo.parent / (repo.name + "-other")
    git(repo, "worktree", "add", "-q", "--detach", str(other))
    setup(repo, ["codex"])
    setup(other, ["codex"])
    setup(repo, remove=True)
    assert not status(other) and (other / "AGENTS.md").exists()
    setup(other, remove=True)
    assert b"/AGENTS.md" not in (repo / ".git/info/exclude").read_bytes()


def test_refuse_linked_exclude(repo):
    path = repo / ".git/info/exclude"
    path.unlink(missing_ok=True)
    target = repo / "custom"
    target.touch()
    path.symlink_to(target)
    with pytest.raises(ValueError, match="linked"):
        setup(repo, ["codex"])
    assert not target.read_bytes()


def test_upgrade_preserves_legacy_files(repo):
    import json

    setup(repo, ["codex"], shared=True)
    config = repo / ".aictx/assistant.json"
    old = json.loads(config.read_text())
    old.pop("excluded")
    old.pop("existing")
    config.write_text(json.dumps(old))
    (repo / ".gitignore").write_text("/.aictx/\n")
    before = status(repo)
    setup(repo)
    assert status(repo) == before
    setup(repo, remove=True)
    assert status(repo) == b"?? .gitignore\n"


def test_preserve_visible_sibling_file(repo):
    git(repo, "commit", "--allow-empty", "-qm", "base")
    other = repo.parent / (repo.name + "-other")
    git(repo, "worktree", "add", "-q", "--detach", str(other))
    (other / "AGENTS.md").write_text("My rules")
    assert "AGENTS.md" in setup(repo, ["codex"])["skipped"]
    assert status(other) == b"?? AGENTS.md\n"


def test_init_git_root(repo):
    from aictx.entrypoint import main

    main(["init", "--repo", str(repo)])
    assert not status(repo) and not (repo / ".gitignore").exists()
    setup(repo, ["codex"])
    main(["init", "--repo", str(repo)])
    assert not status(repo)
