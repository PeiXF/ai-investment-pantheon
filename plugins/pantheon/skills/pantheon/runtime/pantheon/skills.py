import hashlib
import os
import re
from pathlib import Path

from .common import load_json
from .masters import DEFAULT_MASTER, EXPECTATIONS, FINANCE, GROWTH, MASTERS, MOAT, SPECIALISTS, VALUATION
from .masters import get as master_by_key

PLUGIN_VERSION = "2.6.0"
# The reviewer that checks each conclusion against the evidence it cites. Only the research entry runs it, between
# a memo passing its preflight and the memo being saved or compared by the committee chair.
REVIEW = "evidence-review"
REVIEWERS = (REVIEW,)
# Method versions of every master's skill, then of the specialist skills that all masters share, then the reviewers.
VERSIONS = {
    "buffett-investing": "0.4.5",
    "munger-investing": "0.1.1",
    "marks-investing": "0.1.1",
    "business-moat": "0.3",
    "financial-forensics": "0.3",
    "intrinsic-valuation": "0.4",
    "market-expectations": "0.1.1",
    GROWTH: "0.1",
    REVIEW: "0.1",
}
CORE = MASTERS[DEFAULT_MASTER].skill
DEFAULT_ROOT = Path(__file__).resolve().with_name("skill_resources")
# In the source tree each investment master has a directory masters/<key>/, the specialist
# methods that every master can call live under specialists/, and the reviewers under reviewers/.
# Installed plugins and earlier distributions keep one flat directory per skill, which location() also accepts.
SOURCES = {**{master.skill: f"masters/{master.key}" for master in MASTERS.values()},
           **{name: f"specialists/{name}" for name in SPECIALISTS},
           **{name: f"reviewers/{name}" for name in REVIEWERS}}
SKILL_ROOT_VARIABLES = ("PANTHEON_SKILL_ROOT", "PONDUX_SKILL_ROOT", "BUFFETT_SKILL_ROOT")
PLUGIN_NAMES = ("pantheon", "pondux", "ai-buffett")
# Resources the default master loads in each research mode. Every master declares its own in masters.py.
MODES = MASTERS[DEFAULT_MASTER].modes
VALUE_RESOURCES = ["references/dcf.md", "references/method-by-class.md", "assets/valuation-memo.md"]
EXPECTATION_RESOURCES = ["references/reverse-dcf.md", "assets/expectations-handoff.md"]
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
        if skill in SPECIALISTS:
            # A session that can read only a master skill uses the specialist copies bundled inside it.
            copies = [self.location(master.skill) / "references" / "specialists" / skill for master in MASTERS.values()]
            return next((copy for copy in copies if any((copy / entry).is_file() for entry in ENTRY_FILES)), copies[0])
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

    def for_research(self, mode, *, valuation=False, master=DEFAULT_MASTER, conditions=()):
        """Methods for one master's research: its plan for the mode, intrinsic-valuation when a scenario file gives a
        valuation, and market-expectations once the evidence meets the reverse_dcf condition."""
        selected = dict(master_by_key(master).plan(mode))
        if valuation:
            selected[VALUATION] = VALUE_RESOURCES
        if "reverse_dcf" in conditions:
            selected[EXPECTATIONS] = EXPECTATION_RESOURCES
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
