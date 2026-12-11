"""Local plugins: drop a .py file in plugins/ defining
``register(registry)`` and its tools join the agent.

Honest security note: plugins are trusted local code (same trust as the
server itself) — they are OFF by default and only load when the owner
enables them in config (`plugins.enabled: true`). Never load plugins
from untrusted sources.
"""
import importlib.util
from pathlib import Path


def load_plugins(registry, plugins_dir: Path):
    """Load every plugins/*.py; returns list of loaded plugin names.
    A broken plugin is reported in the result, never crashes startup."""
    plugins_dir = Path(plugins_dir)
    loaded, errors = [], {}
    if not plugins_dir.exists():
        return {"loaded": loaded, "errors": errors}
    for path in sorted(plugins_dir.glob("*.py")):
        try:
            spec = importlib.util.spec_from_file_location(
                f"nexus_plugin_{path.stem}", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            if not hasattr(module, "register"):
                raise AttributeError("plugin has no register(registry)")
            module.register(registry)
            loaded.append(path.stem)
        except Exception as e:
            errors[path.stem] = str(e)[:200]
    return {"loaded": loaded, "errors": errors}
