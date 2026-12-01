import shutil
import tarfile
from io import BytesIO
from pathlib import Path

import pytest

from pantheon.cli import DEFAULT_SEC_USER_AGENT


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def release_source(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    from build_release import approved_paths, build_release

    source = tmp_path / "source checkout"
    for relative in approved_paths(ROOT):
        destination = source / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, destination)
    return source, build_release


def test_clean_release_is_reproducible(release_source, tmp_path):
    source, build_release = release_source
    private = (
        ".git/config", ".env", ".pantheon/research.sqlite3", ".pondux/research.sqlite3", "docs/internal-review.md",
        "Pantheon-release-readiness.md", "acceptance/evidence/real-fixtures/private.json",
        "tests/fixtures/research.sqlite3", "skills/ai-buffett/SKILL.md", "plugins/ai-buffett/plugin.json",
        "skills/pondux/SKILL.md", "plugins/pondux/plugin.json",
    )
    for name in private:
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("private fixture", encoding="utf-8")

    first = tmp_path / "first release"
    second = tmp_path / "second release"
    build_release(source, first)
    build_release(source, second)
    assert {path.relative_to(first): path.read_bytes() for path in first.rglob("*") if path.is_file()} == {
        path.relative_to(second): path.read_bytes() for path in second.rglob("*") if path.is_file()
    }
    assert all(not (first / name).exists() for name in private)
    assert (first / ".agents/plugins/marketplace.json").is_file()
    assert (first / ".claude-plugin/marketplace.json").is_file()
    assert (first / "plugins/pantheon/skills/pantheon/SKILL.md").is_file()
    assert (first / "skills/pantheon/SKILL.md").is_file()
    for package in ("pantheon", "pondux", "buffett"):
        assert (first / package / "__main__.py").is_file()
    assert (first / "pantheon/skill_resources/masters/buffett/SKILL.md").is_file()
    assert (first / "tests/fixtures/dcf-single.json").is_file()
    for name in ("LICENSE", "COMMERCIAL-LICENSING.md", "THIRD_PARTY_NOTICES.md"):
        source = (ROOT / name).read_bytes()
        assert (first / name).read_bytes() == source
        for bundle in ("plugins/pantheon", "skills/pantheon", "plugins/pantheon/skills/pantheon"):
            assert (first / bundle / name).read_bytes() == source
    for relative in ("pantheon/cli.py", "skills/pantheon/runtime/pantheon/cli.py",
                     "plugins/pantheon/skills/pantheon/runtime/pantheon/cli.py"):
        source = (first / relative).read_text(encoding="utf-8")
        assert f'DEFAULT_SEC_USER_AGENT = "{DEFAULT_SEC_USER_AGENT}"' in source
    with pytest.raises(FileExistsError):
        build_release(source, first)


def test_clean_release_rejects_sensitive_content_and_symlinks(release_source, tmp_path):
    source, build_release = release_source
    output = tmp_path / "release"
    readme = source / "README.md"
    original = readme.read_bytes()
    for content in (b"sk-" + b"A" * 32, b"sec-contact@" + b"private-company.local", b"/Users/" + b"client/research"):
        readme.write_bytes(original + b"\n" + content)
        with pytest.raises(ValueError, match=r"Potential .*: README\.md"):
            build_release(source, output)
        assert not output.exists()
    readme.write_bytes(original)

    cli_source = source / "pantheon/cli.py"
    original_cli = cli_source.read_bytes()
    cli_source.write_bytes(original_cli + b"\n# secondary@" + b"private-company.local\n")
    with pytest.raises(ValueError, match=r"Potential private contact.*: pantheon/cli\.py"):
        build_release(source, output)
    cli_source.write_bytes(original_cli)

    outside = tmp_path / "external.md"
    outside.write_bytes(original)
    readme.unlink()
    readme.symlink_to(outside)
    with pytest.raises(ValueError, match=r"Symbolic link.*README\.md"):
        build_release(source, output)
    assert not output.exists()


def test_source_distribution_drops_local_ownership(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    from build_release import normalize_sdist

    unknown_owner = tmp_path / "original.tar.gz"
    normalized = tmp_path / "clean.tar.gz"
    data = b"AI Investment Pantheon\n"
    member = tarfile.TarInfo("ai_investment_pantheon-1.0.0/README.md")
    member.uid, member.gid = 501, 20
    member.uname, member.gname = "local-user", "local-group"
    member.pax_headers = {"uid": "501", "uname": "local-user", "SCHILY.gname": "local-group"}
    member.size = len(data)
    with tarfile.open(unknown_owner, "w:gz", format=tarfile.PAX_FORMAT) as archive:
        archive.addfile(member, BytesIO(data))

    normalize_sdist(unknown_owner, normalized)

    with tarfile.open(normalized, "r:gz") as archive:
        [member] = archive.getmembers()
        assert (member.uid, member.gid, member.uname, member.gname) == (0, 0, "", "")
        assert member.pax_headers == {}
        assert archive.extractfile(member).read() == data
