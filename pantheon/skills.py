import hashlib
import os
import re
from pathlib import Path

from .common import load_json

PLUGIN_VERSION = "1.0.3"
VERSIONS = {
    "buffett-investing": "0.4.1",
    "business-moat": "0.2",
    "financial-forensics": "0.2",
    "intrinsic-valuation": "0.2.1",
}
CORE, MOAT, FINANCE, VALUATION = VERSIONS
DEFAULT_ROOT = Path(__file__).resolve().with_name("skill_resources")
# In the source tree each investment master has a directory under masters/, and the specialist
# methods that every master can call live under specialists/. Installed plugins and earlier
# distributions keep one flat directory per skill, which location() also accepts.
SOURCES = {
    "buffett-investing": "masters/buffett",
    "business-moat": "specialists/business-moat",
    "financial-forensics": "specialists/financial-forensics",
    "intrinsic-valuation": "specialists/intrinsic-valuation",
}
SKILL_ROOT_VARIABLES = ("PANTHEON_SKILL_ROOT", "PONDUX_SKILL_ROOT", "BUFFETT_SKILL_ROOT")
PLUGIN_NAMES = ("pantheon", "pondux", "ai-buffett")
MODES = {
    "screen": {CORE: []},
    "moat": {CORE: [], MOAT: ["references/moat-evidence.md", "assets/moat-handoff.md"]},
    "financial": {
        CORE: ["references/financial-review.md"],
        FINANCE: ["references/financial-review.md", "assets/valuation-handoff.md"],
    },
}
MODES["full"] = {
    CORE: ["references/decision-framework.md", "references/evidence-and-handoff.md",
           "references/financial-review.md", "references/update-workflow.md",
           "assets/investment-memo.md", "assets/research-baseline.md"],
    MOAT: MODES["moat"][MOAT],
    FINANCE: MODES["financial"][FINANCE],
}
VALUE_RESOURCES = ["references/dcf.md", "assets/valuation-memo.md"]
DCF_SCRIPT = "scripts/calculate_dcf.py"
ENTRY_FILES = ("SKILL.md", "WORKFLOW.md")
LINK = re.compile(r"\]\(([^\s)#]+)(?:#[^)]*)?\)")


class Skills:
    """Read bundled research methods or an explicitly selected trusted distribution."""

    def __init__(self, root=None):
        configured = next((value for variable in SKILL_ROOT_VARIABLES if (value := os.getenv(variable))), None)
        root = Path(root or configured or DEFAULT_ROOT).expanduser().resolve()
        if root.name == "skills" and (root.parent / "plugin.json").is_file():
            root = root.parent
        manifest = root / "plugin.json"
        self.root = (root / "skills") if manifest.is_file() else root
        if manifest.is_file():
            metadata = load_json(manifest)
            if (not isinstance(metadata, dict) or metadata.get("name") not in PLUGIN_NAMES
                    or metadata.get("version") != PLUGIN_VERSION):
                raise ValueError(f"需要 AI Investment Pantheon {PLUGIN_VERSION}，版本不兼容：{manifest}")

    def location(self, skill):
        if skill not in VERSIONS:
            raise ValueError(f"未知技能 {skill}")
        for directory in (self.root / SOURCES[skill], self.root / skill):
            if any((directory / entry).is_file() for entry in ENTRY_FILES):
                return directory
        if skill != CORE:
            return self.location(CORE) / "references" / "specialists" / skill
        return self.root / skill

    def path(self, skill, relative):
        directory = self.location(skill)
        path = directory / relative
        if relative == "SKILL.md" and not path.is_file() and (directory / "WORKFLOW.md").is_file():
            path = directory / "WORKFLOW.md"
        if not path.resolve().is_relative_to(self.root.resolve()) or not path.is_file():
            raise ValueError(f"技能资源缺失或越出技能目录：{path}。请检查 PANTHEON_SKILL_ROOT。")
        return path

    def bundle(self, skill, resources):
        entry = self.path(skill, "SKILL.md").read_text(encoding="utf-8")
        header = entry.split("---", 2)
        name = rf"^name:\s*{re.escape(skill)}\s*$"
        version = rf"""^\s+version:[ \t]*['"]?{re.escape(VERSIONS[skill])}['"]?[ \t]*$"""
        if len(header) != 3 or header[0] or not all(
            re.search(field, header[1], re.M) for field in (name, version)
        ):
            raise ValueError(f"技能 {skill} 需要版本 {VERSIONS[skill]}：{self.location(skill)}")
        return {
            f"{skill}/SKILL.md": header[2].strip(),
            **{f"{skill}/{item}": self.path(skill, item).read_text(encoding="utf-8") for item in resources},
        }

    def for_research(self, mode, *, valuation=False):
        selected = dict(MODES[mode])
        if valuation:
            selected[VALUATION] = VALUE_RESOURCES
        return {name: body for skill, resources in selected.items()
                for name, body in self.bundle(skill, resources).items()}

    def check(self):
        checked = {}
        for skill, version in VERSIONS.items():
            self.bundle(skill, [])
            directory = self.location(skill)
            documents = sorted(p for p in directory.rglob("*.md")
                               if "specialists" not in p.relative_to(directory).parts)
            for path in documents:
                self.path(skill, path.relative_to(directory))
                for target in LINK.findall(path.read_text(encoding="utf-8")):
                    if "://" not in target and not target.startswith("mailto:"):
                        self.path(skill, path.parent / target)
            checked[skill] = {"version": version, "path": str(directory), "documents": len(documents)}
        dcf = self.path(VALUATION, DCF_SCRIPT)
        checked[VALUATION]["dcf_sha256"] = hashlib.sha256(dcf.read_bytes()).hexdigest()
        return checked
