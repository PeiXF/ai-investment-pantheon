"""Generate the self-contained Codex Skill that skill-installer copies."""

import argparse
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
NAME = "pantheon"
DISPLAY_NAME = "AI Investment Pantheon"
LEGACY_NAME = "ai-buffett"
LAUNCHER = 'python3 -I -B "<本 Skill 目录>/scripts/pantheon_cli.py"'
LICENSE_FILES = ("LICENSE", "COMMERCIAL-LICENSING.md", "THIRD_PARTY_NOTICES.md")


def release_files(read_file=Path.read_bytes, *, name=NAME):
    entry = read_file(ROOT / f".agents/skills/{NAME}-local/SKILL.md").decode("utf-8")
    entry = entry.replace(f"name: {NAME}-local\n", f"name: {name}\n", 1)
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Directory for the generated Skill")
    parser.add_argument("--legacy", action="store_true", help="Use the legacy standalone Skill identifier")
    parser.add_argument("--check", action="store_true", help="Check the generated files without writing")
    args = parser.parse_args()
    name = LEGACY_NAME if args.legacy else NAME
    output = args.output or ROOT / "skills" / name
    files = release_files(name=name)
    existing = {path.relative_to(output) for path in output.rglob("*")
                if path.is_file() and path.name != ".DS_Store" and "__pycache__" not in path.parts}
    if extra := existing - files.keys():
        parser.error("发现未纳入发布清单的文件：" + ", ".join(map(str, sorted(extra))))
    if args.check:
        stale = [str(name) for name, data in files.items()
                 if name not in existing or (output / name).read_bytes() != data]
        if stale:
            parser.error("请重新生成 Skill，待更新：" + ", ".join(stale))
    else:
        for relative, data in files.items():
            path = output / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    print(f"{DISPLAY_NAME} Codex Skill ({name}): {len(files)} files")


if __name__ == "__main__":
    main()
