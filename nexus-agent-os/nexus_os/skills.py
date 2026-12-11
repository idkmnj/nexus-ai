"""Self-improving skills: skills/<name>/SKILL.md with progressive disclosure.

Only name+description are listed up front; full body loads on demand.
New skills proposed after complex success require owner approval by default.
"""
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Skill:
    name: str
    description: str
    path: Path
    source_model: str = ""
    source_path: str = ""  # local | api | manual

    def body(self) -> str:
        return self.path.read_text(encoding="utf-8")


def _parse_frontmatter(text: str) -> dict:
    meta = {}
    if text.startswith("---"):
        end = text.find("---", 3)
        if end > 0:
            for line in text[3:end].splitlines():
                if ":" in line:
                    k, _, v = line.partition(":")
                    meta[k.strip()] = v.strip().strip('"').strip("'")
    return meta


class SkillManager:
    def __init__(self, skills_dir: Path, approval_required: bool = True):
        self.dir = Path(skills_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.approval_required = approval_required
        self.pending = {}  # name -> markdown awaiting approval

    def list_skills(self):
        skills = []
        for skill_md in sorted(self.dir.glob("*/SKILL.md")):
            meta = _parse_frontmatter(skill_md.read_text(encoding="utf-8"))
            skills.append(Skill(
                name=meta.get("name", skill_md.parent.name),
                description=meta.get("description", ""),
                path=skill_md,
                source_model=meta.get("source_model", ""),
                source_path=meta.get("source_path", "")))
        return skills

    def index(self) -> str:
        """Progressive disclosure level 1: names + descriptions only."""
        lines = [f"- {s.name}: {s.description}" for s in self.list_skills()]
        return "\n".join(lines)

    def load(self, name: str) -> str:
        for s in self.list_skills():
            if s.name == name or self.slugify(s.name) == self.slugify(name):
                return s.body()
        raise KeyError(f"Unknown skill: {name}")

    @staticmethod
    def slugify(name: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        if slug:
            return slug
        import hashlib
        return "skill-" + hashlib.sha256(name.encode()).hexdigest()[:10]

    @staticmethod
    def _one_line(text: str, cap: int = 200) -> str:
        # Frontmatter injection guard: a newline in name/description
        # could forge a second `name:` field and spoof another skill.
        return re.sub(r"\s+", " ", str(text or "")).strip()[:cap]

    def _render(self, name, description, steps, source_model="",
                source_path=""):
        # Source tag: which model/path produced the user's own approved
        # workflow steps. One-line sanitized; never a key/URL credential.
        tag = ""
        if source_model or source_path:
            tag = (f"source_model: {self._one_line(source_model, 80)}\n"
                   f"source_path: {self._one_line(source_path, 20)}\n")
        return (f"---\nname: {self.slugify(name)}\n"
                f"description: {self._one_line(description)}\n{tag}---\n\n"
                f"# {self._one_line(name, 120)}\n\n"
                f"{str(steps or '').strip()[:20000]}\n")

    def propose(self, name: str, description: str, steps: str,
                source_model: str = "", source_path: str = "") -> str:
        """Stage a learned skill; saved only after approval (if required)."""
        md = self._render(name, description, steps, source_model,
                          source_path)
        if self.approval_required:
            self.pending[self.slugify(name)] = md
            return f"Skill '{self.slugify(name)}' proposed; awaiting owner approval."
        return self._save(self.slugify(name), md)

    def approve(self, name: str) -> str:
        slug = self.slugify(name)
        if slug not in self.pending:
            raise KeyError(f"No pending skill: {name}")
        return self._save(slug, self.pending.pop(slug))

    def reject(self, name: str) -> str:
        self.pending.pop(self.slugify(name), None)
        return f"Skill '{self.slugify(name)}' rejected."

    def create_or_update(self, name: str, description: str, steps: str,
                         source_model: str = "manual",
                         source_path: str = "manual") -> str:
        """Owner-direct create/edit from dashboard (approval gate is for
        agent-proposed skills, not the owner's own edits)."""
        slug = self.slugify(name)
        return self._save(slug, self._render(name, description, steps,
                                             source_model, source_path))

    def delete(self, name: str) -> str:
        slug = self.slugify(name)
        target = self.dir / slug / "SKILL.md"
        if not target.exists():
            raise KeyError(f"Unknown skill: {name}")
        target.unlink()
        try:
            target.parent.rmdir()
        except OSError:
            pass
        return f"Skill '{slug}' deleted."

    def _save(self, slug: str, md: str) -> str:
        target = self.dir / slug
        target.mkdir(parents=True, exist_ok=True)
        (target / "SKILL.md").write_text(md, encoding="utf-8")
        return f"Skill '{slug}' saved."
