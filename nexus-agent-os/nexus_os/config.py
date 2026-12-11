"""Configuration: tiny YAML-subset parser (stdlib only) + .env loading.

Supports the subset used by config.yaml: nested mappings by indentation,
scalars (str/int/float/bool), and inline lists [a, b]. No external deps.
"""
import os
from pathlib import Path


def _scalar(v: str):
    v = v.strip()
    if v.startswith("[") and v.endswith("]"):
        inner = v[1:-1].strip()
        return [_scalar(x) for x in inner.split(",")] if inner else []
    if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
        return v[1:-1]
    low = v.lower()
    if low in ("true", "yes"):
        return True
    if low in ("false", "no"):
        return False
    if low in ("null", "none", "~"):
        return None
    try:
        return int(v)
    except ValueError:
        pass
    try:
        return float(v)
    except ValueError:
        return v


def parse_yaml(text: str) -> dict:
    root: dict = {}
    stack = [(-1, root)]
    for raw in text.splitlines():
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        line = raw.strip()
        if ":" not in line:
            continue
        key, _, val = line.partition(":")
        key, val = key.strip(), val.strip()
        while stack and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]
        if val == "":
            node: dict = {}
            parent[key] = node
            stack.append((indent, node))
        else:
            parent[key] = _scalar(val)
    return root


def load_env(path: Path) -> dict:
    """Parse .env; enc:v1: secret values are decrypted in memory only.
    A value that fails integrity is dropped (treated as unset) rather
    than ever being used or echoed."""
    from .vault import decrypt
    env = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                v = v.strip().strip('"').strip("'")
                try:
                    env[k.strip()] = decrypt(v)
                except ValueError:
                    continue
    return env


class Config:
    def __init__(self, root: Path):
        self.root = Path(root)
        from .vault import encrypt_env_file
        encrypt_env_file(self.root / ".env")  # migrate plaintext keys
        cfg_path = self.root / "config.yaml"
        self.data = parse_yaml(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else {}
        self.env = {**load_env(self.root / ".env"), **os.environ}

    def get(self, dotted: str, default=None):
        node = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def secret(self, name: str):
        return self.env.get(name) or None
