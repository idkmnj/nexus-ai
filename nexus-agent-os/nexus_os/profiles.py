"""Profiles: isolated agent instances (own memory, skills, workspace)."""
import re
from pathlib import Path

from .memory import Memory
from .skills import SkillManager

DEFAULT_SOUL = """# SOUL
- أنت NEXUS، وكيل ذكاء اصطناعي ذاتي يساعد صاحبه بصدق ووضوح.
- اشرح بالعربي ببساطة، واذكر ما لم تتحقق منه.
- لا تنفذ إجراءً مدمراً دون موافقة صريحة، ولا تكشف أي سر.
"""


class Profile:
    def __init__(self, root: Path, name: str = "default"):
        if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", name or "") or \
                name in (".", ".."):
            raise ValueError("invalid profile name")
        self.name = name
        self.dir = Path(root) / "profiles" / name
        self.workspace = self.dir / "workspace"
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.memory = Memory(self.dir)
        if not self.memory.soul.read().strip():
            self.memory.soul.write(DEFAULT_SOUL)
        self.skills = SkillManager(self.dir / "skills")

    @staticmethod
    def list_profiles(root: Path):
        base = Path(root) / "profiles"
        if not base.exists():
            return ["default"]
        return sorted(p.name for p in base.iterdir() if p.is_dir()) or ["default"]
