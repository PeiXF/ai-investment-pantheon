"""Assemble and audit a fresh public AI Investment Pantheon source tree."""

import argparse
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from build_codex_marketplace import METHODS, PRIVATE_CONTENT, RESOURCE_TYPES
from build_codex_skill import LICENSE_FILES


ROOT = Path(__file__).resolve().parents[1]
PUBLIC_FILES = (
    ".agents/skills/pantheon-local/SKILL.md",
    ".github/ISSUE_TEMPLATE/bug_report.yml",
    ".github/ISSUE_TEMPLATE/commercial_licensing.yml",
    ".github/ISSUE_TEMPLATE/config.yml",
    ".github/ISSUE_TEMPLATE/feature_request.yml",
    ".github/ISSUE_TEMPLATE/support.yml",
    ".github/workflows/cla.yml",
    ".github/workflows/ci.yml",
    ".gitignore",
    "AGENTS.md",
    "CHANGELOG.md",
    "MANIFEST.in",
    "README.md",
    "README.zh-CN.md",
    "CLA.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    *LICENSE_FILES,
    "pyproject.toml",
    "acceptance/blind_review.py",
    "acceptance/evidence/research-quality/synthetic-pair.json",
    "acceptance/real_fixtures.py",
    "acceptance/real-fixtures.json",
    "docs/codex-installation.md",
    "docs/development.md",
    "docs/usage.md",
    "examples/us-large-cap.csv",
    "buffett/__init__.py",
    "buffett/__main__.py",
    "pondux/__init__.py",
    "pondux/__main__.py",
    "scripts/build_codex_marketplace.py",
    "scripts/build_codex_skill.py",
    "scripts/build_release.py",
    "scripts/codex_skill_cli.py",
    "scripts/smoke_codex_marketplace.py",
    "tests/conftest.py",
    "tests/run_offline.py",
    "tests/fixtures/dcf-single.json",
    "tests/fixtures/scenarios.json",
    "tests/fixtures/watchlist.csv",
)
PUBLIC_HIDDEN_DIRECTORIES = {".agents", ".github", ".claude-plugin", ".codex-plugin"}
PRIVATE_NAME = re.compile(
    r"(^|[-_.])(?:credentials?|secrets?|api[-_]?keys?|passwords?)(?=$|[-_.])"
    r"|\.(?:db(?:[-.].*)?|sqlite\w*|log|pem|key|p12|pfx|pyc)$",
    re.IGNORECASE,
)
PRIVATE_PATH = re.compile(rb"\b[A-Z]:[\\/]Users[\\/][^\\/\s]+[\\/]", re.IGNORECASE)
CONTACT = re.compile(rb"[\w.+%-]+@([a-z0-9-]+(?:\.[a-z0-9-]+)+)", re.IGNORECASE)
SEC_DEFAULT_PATHS = {
    Path("pantheon/cli.py"),
    Path("skills/pantheon/runtime/pantheon/cli.py"),
    Path("plugins/pantheon/skills/pantheon/runtime/pantheon/cli.py"),
}
SEC_DEFAULT_LINE = re.compile(
    rb'^DEFAULT_SEC_USER_AGENT = "AI Investment Pantheon [\w.+%-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"$',
    re.MULTILINE,
)
EXAMPLE_DOMAINS = {b"example.com", b"example.net", b"example.org"}
EXAMPLE_SUFFIXES = (b".example", b".invalid", b".test", b".localhost")


def approved_paths(source):
    paths = {Path(name) for name in PUBLIC_FILES}
    for item in (source / "pantheon").rglob("*"):
        relative = item.relative_to(source)
        if item.is_symlink():
            raise ValueError(f"Symbolic link in the release: {relative}")
        if item.suffix == ".py" and "skill_resources" not in relative.parts:
            paths.add(relative)
    paths.update(item.relative_to(source) for item in source.glob("tests/test_*.py"))
    for revision in ("initial", "revised"):
        root = Path("tests/fixtures/sec") / revision
        paths.update(root / name for name in ("CIK9999999999.json", "CIK9999999999-submissions-001.json",
                                              "companyfacts/CIK9999999999.json"))
    for method in METHODS:
        root = Path("pantheon/skill_resources") / METHODS[method]
        paths.add(root / "SKILL.md")
        for directory, suffixes in RESOURCE_TYPES.items():
            for suffix in suffixes:
                paths.update(item.relative_to(source) for item in (source / root / directory).glob(f"*{suffix}"))
    return sorted(paths)


def regular_path(root, relative):
    if any((root / path).is_symlink() for path in (relative, *relative.parents)):
        raise ValueError(f"Symbolic link in the release: {relative}")
    for part in relative.parts:
        if part == ".gitignore" or part in PUBLIC_HIDDEN_DIRECTORIES:
            continue
        if part.startswith(".") or PRIVATE_NAME.search(part):
            raise ValueError(f"Private path in the release: {relative}")
    return root / relative


def read_public_file(root, relative):
    path = regular_path(root, relative)
    if not path.is_file():
        raise ValueError(f"Expected a regular source file: {relative}")
    data = path.read_bytes()
    if PRIVATE_CONTENT.search(data) or PRIVATE_PATH.search(data):
        raise ValueError(f"Potential credential, local path, or binary content: {relative}")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"Expected a UTF-8 text file: {relative}") from None
    # Allow the published SEC contact at its declaration and in generated copies.
    contact_data = SEC_DEFAULT_LINE.sub(b"", data, count=1) if relative in SEC_DEFAULT_PATHS else data
    for domain in CONTACT.findall(contact_data):
        name = domain.lower()
        if name not in EXAMPLE_DOMAINS and not name.endswith(EXAMPLE_SUFFIXES):
            raise ValueError(f"Potential private contact or URL user information: {relative}")
    return data


def generate_distributions(candidate):
    for name in ("build_codex_skill.py", "build_codex_marketplace.py"):
        command = [sys.executable, "-B", str(candidate / "scripts" / name)]
        subprocess.run(command, cwd=candidate, check=True)
        subprocess.run([*command, "--check"], cwd=candidate, check=True)


def normalize_sdist(source, destination):
    with tarfile.open(source, "r:gz") as original, tarfile.open(destination, "w:gz") as scrubbed:
        for member in original:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError(f"Unexpected path in the source distribution: {member.name}")
            member.uid = member.gid = 0
            member.uname = member.gname = ""
            member.pax_headers = {}
            if member.isfile():
                with original.extractfile(member) as contents:
                    scrubbed.addfile(member, contents)
            elif member.isdir():
                scrubbed.addfile(member)
            else:
                raise ValueError(f"Unexpected type in the source distribution: {member.name}")


def build_python_packages(work, candidate, packages):
    build_tree = work / "build-source"
    shutil.copytree(candidate, build_tree)
    raw = work / "raw-packages"
    subprocess.run([sys.executable, "-m", "build", "--outdir", str(raw), str(build_tree)], check=True)
    sources = tuple(raw.glob("*.tar.gz"))
    wheels = tuple(raw.glob("*.whl"))
    if len(sources) != 1 or len(wheels) != 1:
        raise ValueError("Expected one source distribution and one wheel")
    source, = sources
    wheel, = wheels
    packages.mkdir()
    normalize_sdist(source, packages / source.name)
    shutil.copyfile(wheel, packages / wheel.name)


def publish_directories(directories):
    created = []
    try:
        for source, output in directories:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.mkdir()
            created.append(output)
            shutil.copytree(source, output, dirs_exist_ok=True)
    except OSError:
        for output in reversed(created):
            shutil.rmtree(output)
        raise


def build_release(source, output, packages=None):
    for path in (output, packages):
        if path is not None and (path.exists() or path.is_symlink()):
            raise FileExistsError(f"Use a new release output directory: {path}")
    if packages is not None and (output.resolve().is_relative_to(packages.resolve())
                                 or packages.resolve().is_relative_to(output.resolve())):
        raise ValueError("Use separate source and package output directories")
    paths = approved_paths(source)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".pantheon-release-", dir=output.parent) as temporary:
        work = Path(temporary).resolve()
        candidate = work / "source"
        for relative in paths:
            target = candidate / relative
            data = read_public_file(source, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        generate_distributions(candidate)
        for path in sorted(candidate.rglob("*")):
            relative = path.relative_to(candidate)
            if path.is_dir():
                regular_path(candidate, relative)
            else:
                read_public_file(candidate, relative)
        directories = [(candidate, output)]
        if packages is not None:
            clean_packages = work / "packages"
            build_python_packages(work, candidate, clean_packages)
            directories.append((clean_packages, packages))
        publish_directories(directories)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New public source directory")
    parser.add_argument("--packages", type=Path, help="New directory for the wheel and cleaned source distribution")
    args = parser.parse_args()
    output = args.output.absolute()
    packages = args.packages.absolute() if args.packages is not None else None
    try:
        build_release(ROOT, output, packages)
    except (OSError, ValueError, subprocess.CalledProcessError, tarfile.TarError) as error:
        parser.error(str(error))
    print(f"AI Investment Pantheon source release: {output}")
    if packages is not None:
        print(f"AI Investment Pantheon Python distributions: {packages}")


if __name__ == "__main__":
    main()
