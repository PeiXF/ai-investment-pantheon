import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from pantheon.masters import MASTERS, SPECIALISTS
from pantheon.skills import CORE, DCF_SCRIPT, LINK, PLUGIN_VERSION, REVIEWERS, SOURCES, VERSIONS, Skills


ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/PeiXF/ai-investment-pantheon"
AUTHOR = {"name": "Xianfeng Pei", "url": "https://github.com/PeiXF"}
PUBLISHER = {"author": AUTHOR, "homepage": REPOSITORY, "repository": REPOSITORY}
BUILDER = ROOT / "scripts/build_codex_marketplace.py"
INDEX = Path(".agents/plugins/marketplace.json")
CLAUDE_INDEX = Path(".claude-plugin/marketplace.json")
CLAUDE_MANIFEST = Path(".claude-plugin/plugin.json")
PLUGIN = Path("plugins/pantheon")
SOURCE = ROOT / "pantheon/skill_resources"


def build(*args, check=True):
    return subprocess.run([sys.executable, "-B", str(BUILDER), *map(str, args)],
                          capture_output=True, text=True, check=check, timeout=15)


def file_contents(root):
    return {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def read_manifest(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_marketplace_manifests():
    index = read_manifest(ROOT / INDEX)
    assert index == {
        "name": "pantheon", "interface": {"displayName": "AI Investment Pantheon"},
        "plugins": [{
            "name": "pantheon", "source": {"source": "local", "path": "./plugins/pantheon"},
            "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
            "category": "Finance",
        }],
    }
    entry, = index["plugins"]
    directory = (ROOT / entry["source"]["path"]).resolve(strict=True)
    assert directory == ROOT / PLUGIN
    portable = read_manifest(directory / "plugin.json")
    codex = read_manifest(directory / ".codex-plugin/plugin.json")
    assert set(portable) == {"$schema", "name", "version", "description", *PUBLISHER, "extensions"}
    assert set(codex) == {"name", "version", "description", *PUBLISHER, "skills", "interface"}
    assert portable["$schema"] == "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
    for key, value in PUBLISHER.items():
        assert portable[key] == codex[key] == value
    assert portable["name"] == codex["name"] == entry["name"]
    assert codex["version"] == portable["version"] == PLUGIN_VERSION
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8").split("[project]", 1)[1]
    assert f'version = "{PLUGIN_VERSION}"' in project.split("\n[", 1)[0].splitlines()
    for readme in ("README.md", "README.zh-CN.md"):
        # The version badge is a fixed label, so every release updates it with the plugin version.
        text = (ROOT / readme).read_text(encoding="utf-8")
        assert f'alt="Version {PLUGIN_VERSION}"' in text and f"badge/Version-{PLUGIN_VERSION}-" in text
    assert codex["description"] == portable["description"]
    assert codex["skills"] == "./skills/"
    assert portable["extensions"] == {"com.openai": {"interface": codex["interface"]}}
    assert codex["interface"] == {
        "displayName": index["interface"]["displayName"],
        "shortDescription": "Evidence-based stock research", "category": entry["category"],
        "developerName": AUTHOR["name"], "websiteURL": REPOSITORY,
    }


def test_claude_marketplace_manifests_and_default_skill_layout():
    index = read_manifest(ROOT / CLAUDE_INDEX)
    codex_index = read_manifest(ROOT / INDEX)
    [entry] = index["plugins"]
    [codex_entry] = codex_index["plugins"]
    assert entry == {"name": "pantheon", "source": "./plugins/pantheon"}
    assert entry["source"] == codex_entry["source"]["path"]
    directory = (ROOT / entry["source"]).resolve(strict=True)
    assert directory == ROOT / PLUGIN

    portable = read_manifest(directory / "plugin.json")
    claude = read_manifest(directory / CLAUDE_MANIFEST)
    assert index == {
        "name": codex_index["name"], "owner": {"name": AUTHOR["name"]},
        "description": portable["description"], "plugins": [entry],
    }
    assert claude == {
        "name": entry["name"], "version": PLUGIN_VERSION, "description": portable["description"],
        "displayName": codex_index["interface"]["displayName"], **PUBLISHER,
    }
    assert claude["version"] == portable["version"]

    skill_files = (directory / "skills").glob("*/SKILL.md")
    commands = set()
    for skill_file in skill_files:
        header = skill_file.read_text(encoding="utf-8").split("\n---\n", 1)[0].splitlines()
        assert header[0] == "---"
        name = skill_file.parent.name
        assert f"name: {name}" in header
        commands.add(f"/{claude['name']}:{name}")
    assert commands == {
        "/pantheon:pantheon", "/pantheon:buffett-investing", "/pantheon:munger-investing", "/pantheon:marks-investing",
        "/pantheon:business-moat", "/pantheon:financial-forensics", "/pantheon:intrinsic-valuation",
        "/pantheon:market-expectations", "/pantheon:growth-runway", "/pantheon:industry-research",
        "/pantheon:evidence-review",
    }


def test_marketplace_skills_and_routing_contract(tmp_path):
    skills = ROOT / PLUGIN / "skills"
    methods = Skills(SOURCE)
    assert {path.relative_to(skills).as_posix() for path in skills.glob("*/SKILL.md")} == {
        f"{name}/SKILL.md" for name in (*VERSIONS, "pantheon")
    }
    fallback = Path("references/specialists")
    specialists = set(SPECIALISTS)
    master_skills = {master.skill for master in MASTERS.values()}
    assert master_skills | specialists | set(REVIEWERS) == set(VERSIONS)
    for name in methods.check():
        expected = file_contents(SOURCE / SOURCES[name])
        if name in master_skills:
            for specialist in specialists:
                expected.update({fallback / specialist / path: data
                                 for path, data in file_contents(SOURCE / SOURCES[specialist]).items()})
        assert file_contents(skills / name) == expected
    agent = skills / "pantheon"
    runtime = Skills(agent / "runtime/pantheon/skill_resources")
    installed = Skills(skills)
    assert installed.check().keys() == methods.check().keys()
    assert runtime.check()["intrinsic-valuation"]["dcf_sha256"] == methods.check()["intrinsic-valuation"]["dcf_sha256"]
    for master in MASTERS.values():
        # A session that can read only this master's skill still reaches the specialists bundled inside it.
        shutil.copytree(skills / master.skill, tmp_path / master.key / master.skill)
        single_skill = Skills(tmp_path / master.key)
        for mode in master.modes:
            expected = methods.for_research(mode, valuation=True, master=master.key)
            assert runtime.for_research(mode, valuation=True, master=master.key) == expected
            assert installed.for_research(mode, valuation=True, master=master.key) == expected
            assert single_skill.for_research(mode, valuation=True, master=master.key) == expected
    route = skills / CORE / "references/routing-rules.md"
    instructions = route.read_text(encoding="utf-8")
    assert "../<专业名>/SKILL.md" in instructions
    for name in REVIEWERS:
        # Only the research entry runs a reviewer, so no master skill carries a copy of it.
        assert not any((skills / master.skill / fallback / name).exists() for master in MASTERS.values())
    for name in specialists:
        assert f"`{name}`" in instructions
        assert (route.parent.parent / f"../{name}/SKILL.md").is_file()
        assert (route.parent / fallback.name / name / "SKILL.md").is_file()
    for path in skills.rglob("*.md"):
        for link in LINK.findall(path.read_text(encoding="utf-8")):
            if "://" not in link and not link.startswith("mailto:"):
                target = (path.parent / link).resolve(strict=True)
                assert target.is_file() and target.is_relative_to(skills)


def test_builder_uses_the_runtime_skill_layout(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    from build_codex_marketplace import METHODS

    assert METHODS == SOURCES
    assert list(METHODS) == list(VERSIONS)
    assert next(iter(METHODS)) == CORE


def test_marketplace_rebuild_matches_checkout(tmp_path):
    build("--check")
    roots = [tmp_path / "first marketplace", tmp_path / "second marketplace"]
    for root in roots:
        build("--output", root)
        build("--output", root, "--check")
        assert (root / INDEX).read_bytes() == (ROOT / INDEX).read_bytes()
        assert (root / CLAUDE_INDEX).read_bytes() == (ROOT / CLAUDE_INDEX).read_bytes()
        assert file_contents(root / PLUGIN) == file_contents(ROOT / PLUGIN)


def test_relocated_claude_marketplace_runtime(tmp_path):
    [entry] = read_manifest(ROOT / CLAUDE_INDEX)["plugins"]
    install = tmp_path / "Claude plugin cache" / PLUGIN_VERSION
    shutil.copytree(ROOT / entry["source"], install)
    home = tmp_path / "home"
    home.mkdir()
    work = tmp_path / "research workspace"
    work.mkdir()
    fixture = work / "valuation.json"
    shutil.copyfile(ROOT / "tests/fixtures/dcf-single.json", fixture)

    agent = install / "skills/pantheon"
    command = [sys.executable, "-I", "-B", str(agent / "scripts/pantheon_cli.py")]

    def cli(*args):
        run = subprocess.run([*command, *args], cwd=work, env={"HOME": str(home), "USERPROFILE": str(home)},
                             encoding="utf-8", capture_output=True, check=True, timeout=15)
        return json.loads(run.stdout)

    methods = cli("doctor")["skills"]
    runtime = agent / "runtime/pantheon/skill_resources"
    assert {name: Path(method["path"]) for name, method in methods.items()} == {
        name: runtime / SOURCES[name] for name in VERSIONS
    }
    assert Path(cli("storage")["data_dir"]) == home / ".pantheon"
    valuation = cli("value", str(fixture))
    assert valuation["result"]["value_per_share"] == "30.000000"
    assert valuation["calculator_sha256"] == methods["intrinsic-valuation"]["dcf_sha256"]


@pytest.mark.parametrize("damage", ["path", "version", "claude path", "claude version", "claude manifest",
                                    "missing", "link", "local file"])
def test_marketplace_rejects_invalid_release(tmp_path, damage):
    build("--output", tmp_path)
    index = tmp_path / INDEX
    manifest = tmp_path / PLUGIN / "plugin.json"
    dcf = tmp_path / PLUGIN / "skills/intrinsic-valuation" / DCF_SCRIPT
    if damage == "path":
        data = read_manifest(index)
        data["plugins"][0]["source"]["path"] = "../outside"
        index.write_text(json.dumps(data), encoding="utf-8")
    elif damage == "version":
        data = read_manifest(manifest)
        data["version"] = "0.0.0"
        manifest.write_text(json.dumps(data), encoding="utf-8")
    elif damage == "claude path":
        claude_index = tmp_path / CLAUDE_INDEX
        data = read_manifest(claude_index)
        data["plugins"][0]["source"] = "./../outside"
        claude_index.write_text(json.dumps(data), encoding="utf-8")
    elif damage == "claude version":
        claude_manifest = tmp_path / PLUGIN / CLAUDE_MANIFEST
        data = read_manifest(claude_manifest)
        data["version"] = "0.0.0"
        claude_manifest.write_text(json.dumps(data), encoding="utf-8")
    elif damage == "claude manifest":
        (tmp_path / PLUGIN / CLAUDE_MANIFEST).unlink()
    elif damage == "missing":
        dcf.unlink()
    elif damage == "link":
        dcf.unlink()
        dcf.symlink_to(SOURCE / SOURCES["intrinsic-valuation"] / DCF_SCRIPT)
    else:
        (tmp_path / PLUGIN / "research.sqlite3").touch()
    assert build("--output", tmp_path, "--check", check=False).returncode == 2
