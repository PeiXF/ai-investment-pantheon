"""Generate or check the repository's Codex and Claude Code marketplaces."""

import argparse
import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
NAME = "pantheon"
DISPLAY_NAME = "AI Investment Pantheon"
LAUNCHER = 'python3 -I -B "<本 Skill 目录>/scripts/pantheon_cli.py"'
LICENSE_FILES = ("LICENSE", "THIRD_PARTY_NOTICES.md")
DESCRIPTION = "Evidence-based research and valuation for US non-financial companies."
SHORT_DESCRIPTION = "Evidence-based stock research"
REPOSITORY = "https://github.com/PeiXF/ai-investment-pantheon"
AUTHOR_NAME = "Xianfeng Pei"
AUTHOR = {"name": AUTHOR_NAME, "url": "https://github.com/PeiXF"}
CATEGORY = "Finance"
SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
MARKETPLACE = Path(".agents/plugins/marketplace.json")
CLAUDE_MARKETPLACE = Path(".claude-plugin/marketplace.json")
PLUGIN = Path("plugins") / NAME
# Each method keeps its source directory under pantheon/skill_resources: the masters who lead research
# first, then the specialists they call, then the reviewers the research entry runs before saving.
# Plugins install every method as a flat skills/<name>.
METHODS = {
    "buffett-investing": "masters/buffett",
    "munger-investing": "masters/munger",
    "marks-investing": "masters/marks",
    "business-moat": "specialists/business-moat",
    "financial-forensics": "specialists/financial-forensics",
    "intrinsic-valuation": "specialists/intrinsic-valuation",
    "market-expectations": "specialists/market-expectations",
    "growth-runway": "specialists/growth-runway",
    "industry-research": "specialists/industry-research",
    "evidence-review": "reviewers/evidence-review",
}
RESOURCE_TYPES = {"agents": {".yaml"}, "assets": {".csv", ".md"}, "references": {".md"}, "scripts": {".py"}}
PRIVATE_PART = re.compile(r"(?:^\.|^__pycache__$|(?:^|[-_])(?:credentials?|secrets?|api[-_]?keys?)(?:$|[-_.]))", re.I)
PRIVATE_CONTENT = re.compile(
    rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{24,}"
    rb"|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|(?:AKIA|ASIA)[A-Z0-9]{16})\b"
    rb"|/(?:Users|home)/[^/\s]+/|\x00"
)


def json_bytes(data):
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def plugin_version():
    source = read_source(ROOT / "pantheon/skills.py").decode("utf-8")
    versions = re.findall(r'^PLUGIN_VERSION\s*=\s*"((?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*))"\s*$',
                          source, re.M)
    if len(versions) != 1:
        raise ValueError("pantheon/skills.py must specify one major.minor.patch PLUGIN_VERSION")
    return versions[0]


def read_source(path):
    relative = path.relative_to(ROOT)
    if any((ROOT / item).is_symlink() for item in (relative, *relative.parents)) or not path.is_file():
        raise ValueError(f"Expected a regular source file: {relative}")
    if any(PRIVATE_PART.search(part) for part in relative.parts if part != ".agents"):
        raise ValueError(f"Private or hidden source path: {relative}")
    data = path.read_bytes()
    if PRIVATE_CONTENT.search(data):
        raise ValueError(f"Potential credential, local path, or binary file: {relative}")
    return data


def agent_files(read_file=Path.read_bytes):
    """Bundle the research agent skill with its own copy of the Python runtime and methods."""
    entry = read_file(ROOT / f".agents/skills/{NAME}-local/SKILL.md").decode("utf-8")
    entry = entry.replace(f"name: {NAME}-local\n", f"name: {NAME}\n", 1)
    entry = entry.replace(f"# 本地 {DISPLAY_NAME}", f"# {DISPLAY_NAME}", 1)
    entry = entry.replace("在当前项目根目录执行", "保持当前工作目录，将路径替换为本 Skill 的实际安装位置后执行", 1)
    entry = entry.replace("python3 -m pantheon", LAUNCHER)
    entry = entry.replace("../../../examples/us-large-cap.csv", "assets/us-large-cap.csv")
    files = {
        Path("SKILL.md"): entry.encode("utf-8"),
        Path("scripts/pantheon_cli.py"): read_file(ROOT / "scripts/codex_skill_cli.py"),
    }
    files.update({Path(name): read_file(ROOT / name) for name in LICENSE_FILES})
    runtime = ROOT / "pantheon"
    for source in sorted(runtime.rglob("*.py")):
        relative = source.relative_to(runtime)
        if relative.parts[0] != "skill_resources":
            files[Path("runtime/pantheon") / relative] = read_file(source)
    for source in sorted((runtime / "skill_resources").rglob("*")):
        if source.suffix not in {".csv", ".md", ".py", ".yaml"} or not source.is_file():
            continue
        relative = source.relative_to(runtime)
        if source.name == "SKILL.md":
            relative = relative.with_name("WORKFLOW.md")
        files[Path("runtime/pantheon") / relative] = read_file(source)
    files[Path("assets/us-large-cap.csv")] = read_file(ROOT / "examples/us-large-cap.csv")
    return files


def release_files_for_marketplace():
    version = plugin_version()
    interface = {
        "displayName": DISPLAY_NAME, "shortDescription": SHORT_DESCRIPTION, "category": CATEGORY,
        "developerName": AUTHOR_NAME, "websiteURL": REPOSITORY,
    }
    identity = {"name": NAME, "version": version, "description": DESCRIPTION}
    publisher = {"author": AUTHOR, "homepage": REPOSITORY, "repository": REPOSITORY}
    plugin_source = f"./{PLUGIN.as_posix()}"
    files = {
        MARKETPLACE: json_bytes({
            "name": NAME,
            "interface": {"displayName": DISPLAY_NAME},
            "plugins": [{
                "name": NAME,
                "source": {"source": "local", "path": plugin_source},
                "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                "category": CATEGORY,
            }],
        }),
        PLUGIN / "plugin.json": json_bytes({
            "$schema": SCHEMA, **identity, **publisher,
            "extensions": {"com.openai": {"interface": interface}},
        }),
        PLUGIN / ".codex-plugin/plugin.json": json_bytes({
            **identity, **publisher, "skills": "./skills/", "interface": interface,
        }),
        CLAUDE_MARKETPLACE: json_bytes({
            "name": NAME,
            "owner": {"name": AUTHOR_NAME},
            "description": DESCRIPTION,
            "plugins": [{"name": NAME, "source": plugin_source}],
        }),
        PLUGIN / ".claude-plugin/plugin.json": json_bytes({
            **identity, "displayName": DISPLAY_NAME, **publisher,
        }),
    }
    files.update({PLUGIN / name: read_source(ROOT / name) for name in LICENSE_FILES})
    for path in (ROOT / "pantheon").rglob("*"):
        if path.is_symlink():
            raise ValueError(f"Symbolic link in runtime source: {path.relative_to(ROOT)}")

    resources = ROOT / "pantheon/skill_resources"
    skill_root = PLUGIN / "skills"
    masters = [name for name, source in METHODS.items() if source.startswith("masters/")]
    for name in METHODS:
        source = resources / METHODS[name]
        entry = Path("SKILL.md")
        method_files = {entry: read_source(source / entry)}
        for path in sorted(source.rglob("*")):
            relative = path.relative_to(source)
            allowed = RESOURCE_TYPES.get(relative.parts[0], ())
            if path.is_file() and path.suffix in allowed:
                method_files[relative] = read_source(path)
        destinations = [skill_root / name]
        if METHODS[name].startswith("specialists/"):
            # Each master skill carries the specialists so a session that reads only that skill can call them.
            destinations.extend(skill_root / master / "references/specialists" / name for master in masters)
        for target in destinations:
            files.update({target / path: data for path, data in method_files.items()})

    agent = skill_root / NAME
    files.update({agent / path: data for path, data in agent_files(read_source).items()})
    return files


def check_output_paths(root, files):
    directories = {parent for name in files for parent in name.parents}
    for relative in sorted(directories):
        path = root / relative
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise ValueError(f"Expected a real directory: {path}")
    for path in (root / PLUGIN).rglob("*"):
        relative = path.relative_to(root)
        if relative not in directories and relative not in files:
            raise ValueError(f"Unexpected path in the plugin distribution: {relative}")
    for relative in files:
        path = root / relative
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f"Expected a regular distribution file: {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT, help="Marketplace root directory")
    parser.add_argument("--check", action="store_true", help="Verify the release files without writing")
    args = parser.parse_args()
    try:
        files = release_files_for_marketplace()
        check_output_paths(args.output, files)
        stale = [name for name, data in files.items() if not (args.output / name).is_file()
                 or (args.output / name).read_bytes() != data]
        if args.check and stale:
            raise ValueError("Regenerate the marketplace release: " + ", ".join(map(str, sorted(stale))))
        for name in stale:
            path = args.output / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(files[name])
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f"{DISPLAY_NAME} Codex and Claude Code marketplaces: {len(files)} files")


if __name__ == "__main__":
    main()
