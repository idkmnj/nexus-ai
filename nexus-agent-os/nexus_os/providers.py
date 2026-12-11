"""LLM provider presets + live connection testing.

All real providers speak the OpenAI-Compatible API: the owner only needs
Base URL + API Key + Model Name. Presets fill the Base URL (and a starter
model) for OpenRouter / Groq / Google Gemini / OpenAI / Ollama; "custom"
accepts any OpenAI-compatible endpoint. Keys are held server-side only:
never returned to the dashboard, never logged, and stripped from errors.
"""
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from .security import redact


@dataclass
class Message:
    role: str
    content: str


# preset -> label, default base_url, starter model, env var holding its key
PRESETS = {
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "openai/gpt-4o-mini",
        "api_key_env": "OPENROUTER_API_KEY",
    },
    "groq": {
        "label": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "model": "llama-3.3-70b-versatile",
        "api_key_env": "GROQ_API_KEY",
    },
    "gemini": {
        "label": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.0-flash",
        "api_key_env": "GEMINI_API_KEY",
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "api_key_env": "OPENAI_API_KEY",
    },
    "ollama": {
        "label": "Ollama (محلي)",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen3.5:4b",
        "api_key_env": "",
    },
    "vllm": {
        "label": "vLLM (محلي)",
        "base_url": "http://127.0.0.1:8000/v1",
        "model": "",
        "api_key_env": "",
    },
    "anthropic": {
        "label": "Anthropic",
        "base_url": "https://api.anthropic.com",
        "model": "claude-sonnet-4-5",
        "api_key_env": "ANTHROPIC_API_KEY",
    },
    # API-path catalog providers (own key / custom base URL; model
    # names are editable starters — availability is the provider's).
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-v4",
        "api_key_env": "DEEPSEEK_API_KEY",
    },
    "glm": {
        "label": "GLM (Zhipu)",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-5.3",
        "api_key_env": "GLM_API_KEY",
    },
    "minimax": {
        "label": "MiniMax",
        "base_url": "https://api.minimax.io/v1",
        "model": "minimax-m3",
        "api_key_env": "MINIMAX_API_KEY",
    },
    "kimi": {
        "label": "Kimi (Moonshot)",
        "base_url": "https://api.moonshot.ai/v1",
        "model": "kimi-k3",
        "api_key_env": "KIMI_API_KEY",
    },
    "grok": {
        "label": "Grok (xAI)",
        "base_url": "https://api.x.ai/v1",
        "model": "grok-4",
        "api_key_env": "GROK_API_KEY",
    },
    # Local-path runtimes (on the user's device, no key).
    "lmstudio": {
        "label": "LM Studio (محلي)",
        "base_url": "http://127.0.0.1:1234/v1",
        "model": "gemma-4-12b",
        "api_key_env": "",
    },
    "llamacpp": {
        "label": "llama.cpp (محلي)",
        "base_url": "http://127.0.0.1:8080/v1",
        "model": "gemma-4-e2b",
        "api_key_env": "",
    },
    "custom": {
        "label": "مخصص (OpenAI-Compatible)",
        "base_url": "",
        "model": "",
        "api_key_env": "",
    },
    "pollinations": {
        "label": "🆓 مجاني جاهز — Pollinations (بدون مفتاح/حساب)",
        "base_url": "https://text.pollinations.ai/openai",
        "model": "openai-fast",
        "api_key_env": "",
    },
    "mock": {
        "label": "تجريبي (Mock — بدون اتصال)",
        "base_url": "",
        "model": "mock-1",
        "api_key_env": "",
    },
}

# Unified picker categories: free (keyless) / own-key / local / mock.
_CATEGORIES = {"pollinations": "free", "ollama": "local", "vllm": "local",
               "lmstudio": "local", "llamacpp": "local", "mock": "mock"}
for _name, _preset in PRESETS.items():
    _preset.setdefault("category", _CATEGORIES.get(_name, "own-key"))

ALIASES = {
    "google": "gemini", "google-gemini": "gemini", "gemini-api": "gemini",
    "openai-compatible": "custom", "openai_compatible": "custom",
    "compatible": "custom",
}


def normalize_provider(name: str) -> str:
    name = (name or "mock").strip().lower()
    return ALIASES.get(name, name)


@dataclass
class ProviderConfig:
    name: str = "mock"
    model: str = "mock-1"
    base_url: str = ""
    api_key_env: str = ""
    temperature: float = 0.4
    max_tokens: int = 2048
    timeout: int = 120
    # Server-side only; excluded from repr so it can never leak into logs.
    api_key: str = field(default="", repr=False)

    def __post_init__(self):
        self.name = normalize_provider(self.name)
        preset = PRESETS.get(self.name, {})
        if not self.base_url:
            self.base_url = preset.get("base_url", "")
        self.base_url = (self.base_url or "").rstrip("/")
        if not self.model:
            self.model = preset.get("model", "")
        if not self.api_key_env:
            self.api_key_env = preset.get("api_key_env", "")


class ProviderError(RuntimeError):
    pass


class BaseProvider:
    cfg = None

    def chat(self, messages, tools=None) -> str:
        raise NotImplementedError

    def test_connection(self) -> dict:
        """Live status. Real providers override with an actual model call."""
        return {"ok": True, "provider": getattr(self.cfg, "name", "mock"),
                "model": getattr(self.cfg, "model", "mock-1"),
                "latency_ms": 0, "models": [], "model_available": True,
                "error": "", "note": "offline mock — no network call"}


def _clean_error(text, api_key="") -> str:
    text = str(text)
    if api_key:
        text = text.replace(api_key, "[REDACTED]")
    return redact(text)[:400]


def _request_json(url, payload, headers, timeout, api_key=""):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/json", **headers},
        method="POST" if payload is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(4_000_001)
            if len(raw) > 4_000_000:
                raise ProviderError("provider response too large")
            return resp.status, json.loads(raw.decode() or "{}")
    except urllib.error.HTTPError as e:
        body = e.read(65536).decode(errors="replace")
        raise ProviderError(
            _clean_error(f"HTTP {e.code}: {body}", api_key)) from e
    except Exception as e:  # network / timeout / bad JSON
        raise ProviderError(_clean_error(e, api_key)) from e


def _post_json(url, payload, headers, timeout, api_key=""):
    return _request_json(url, payload, headers, timeout, api_key)[1]


class OpenAICompatProvider(BaseProvider):
    """OpenAI, OpenRouter, Groq, Gemini (OpenAI-compat), Ollama, vLLM, custom."""

    def __init__(self, cfg: ProviderConfig, api_key=None):
        self.cfg = cfg
        self.base = cfg.base_url.rstrip("/")
        if not self.base:
            raise ProviderError(
                f"No base_url for provider {cfg.name!r} — set Base URL")
        self.api_key = api_key if api_key is not None else (cfg.api_key or None)

    def _headers(self):
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    def chat(self, messages, tools=None) -> str:
        payload = {
            "model": self.cfg.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": self.cfg.temperature,
            "max_tokens": self.cfg.max_tokens,
        }
        data = _post_json(f"{self.base}/chat/completions", payload,
                          self._headers(), self.cfg.timeout, self.api_key or "")
        try:
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            raise ProviderError(_clean_error(
                f"Unexpected response shape: {str(data)[:300]}",
                self.api_key or "")) from e

    def list_models(self, timeout=15):
        _, data = _request_json(f"{self.base}/models", None, self._headers(),
                                timeout, self.api_key or "")
        items = data.get("data") or data.get("models") or []
        names = []
        for item in items:
            name = item.get("id") or item.get("name") if isinstance(item, dict) else item
            if name:
                names.append(str(name))
        return names

    def test_connection(self) -> dict:
        """Actually call the model (tiny ping) + list models when available.

        Status is only "ok" when a real chat completion succeeds, so the
        dashboard never shows green for a dead endpoint or a wrong key.
        """
        started = time.monotonic()
        result = {"ok": False, "provider": self.cfg.name,
                  "model": self.cfg.model, "base_url": self.base,
                  "latency_ms": None, "models": [], "model_available": None,
                  "error": "", "note": ""}
        try:
            result["models"] = self.list_models(
                timeout=min(15, self.cfg.timeout))[:200]
            result["model_available"] = (
                self.cfg.model in result["models"] if result["models"] else None)
        except ProviderError as e:
            result["note"] = f"model list unavailable: {e}"
        ping = ProviderConfig(
            name=self.cfg.name, model=self.cfg.model, base_url=self.base,
            temperature=0, max_tokens=8, timeout=min(30, self.cfg.timeout))
        try:
            OpenAICompatProvider(ping, self.api_key).chat(
                [Message("user", "ping")])
            result["ok"] = True
            if result["model_available"] is None:
                result["model_available"] = True
        except ProviderError as e:
            result["error"] = _clean_error(e, self.api_key or "")
        result["latency_ms"] = round((time.monotonic() - started) * 1000)
        return result


class PollinationsProvider(OpenAICompatProvider):
    """Keyless free route. POST quota is per-IP (shared hosts exhaust
    it); the classic GET route answers when POST returns 402."""
    def chat(self, messages, tools=None) -> str:
        try:
            return super().chat(messages, tools=tools)
        except ProviderError:
            pass  # quota/pressure: classic GET route below
        prompt = "\n\n".join(
            f"{m.role}: {m.content}" for m in messages)[-12000:]
        url = ("https://text.pollinations.ai/"
               + urllib.parse.quote(prompt, safe="")
               + "?model=" + urllib.parse.quote(self.cfg.model))
        req = urllib.request.Request(url, headers={"User-Agent": "NEXUS-Agent"})
        try:
            with urllib.request.urlopen(req, timeout=self.cfg.timeout) as r:
                text = r.read(1_000_001).decode(errors="replace").strip()
        except Exception as e:
            raise ProviderError(_clean_error(e)) from e
        if not text:
            raise ProviderError("free route returned empty reply")
        return text


class AnthropicProvider(BaseProvider):
    def __init__(self, cfg: ProviderConfig, api_key=None):
        self.cfg = cfg
        self.api_key = api_key if api_key is not None else (cfg.api_key or None)
        self.base = cfg.base_url.rstrip("/") or "https://api.anthropic.com"

    def chat(self, messages, tools=None) -> str:
        if not self.api_key:
            raise ProviderError("ANTHROPIC_API_KEY not set")
        system = "\n".join(m.content for m in messages if m.role == "system")
        turns = [{"role": m.role, "content": m.content}
                 for m in messages if m.role in ("user", "assistant")]
        payload = {"model": self.cfg.model, "max_tokens": self.cfg.max_tokens,
                   "system": system, "messages": turns}
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}
        data = _post_json(f"{self.base}/v1/messages", payload, headers,
                          self.cfg.timeout, self.api_key or "")
        try:
            return "".join(b.get("text", "") for b in data["content"]
                           if b.get("type") == "text")
        except (KeyError, TypeError) as e:
            raise ProviderError(_clean_error(
                f"Unexpected response shape: {str(data)[:300]}",
                self.api_key or "")) from e

    def test_connection(self) -> dict:
        started = time.monotonic()
        result = {"ok": False, "provider": "anthropic", "model": self.cfg.model,
                  "base_url": self.base, "latency_ms": None, "models": [],
                  "model_available": None, "error": "", "note": ""}
        ping_cfg = ProviderConfig(name="anthropic", model=self.cfg.model,
                                  base_url=self.base, max_tokens=8,
                                  timeout=min(30, self.cfg.timeout))
        try:
            AnthropicProvider(ping_cfg, self.api_key).chat(
                [Message("user", "ping")])
            result["ok"] = True
            result["model_available"] = True
        except ProviderError as e:
            result["error"] = _clean_error(e, self.api_key or "")
        result["latency_ms"] = round((time.monotonic() - started) * 1000)
        return result


class MockProvider(BaseProvider):
    """Offline deterministic brain for tests and first run."""

    def __init__(self, script=None):
        self.script = list(script or [])
        self.calls = []
        self.cfg = ProviderConfig(name="mock", model="mock-1")

    def chat(self, messages, tools=None) -> str:
        self.calls.append(list(messages))
        if self.script:
            return self.script.pop(0)
        last = messages[-1].content if messages else ""
        if last.startswith("Tool result from"):
            lines = [ln for ln in last.splitlines()[1:] if ln.strip()]
            return lines[0] if lines else "Done."
        if "calculate" in last.lower() or "احسب" in last:
            expr = "".join(c for c in last if c in "0123456789+-*/(). ")
            if expr.strip():
                return json.dumps(
                    {"tool": "calculator", "args": {"expression": expr.strip()}})
        return f"[mock] {last[:200]}"


def make_provider(cfg: ProviderConfig, config=None) -> BaseProvider:
    key = cfg.api_key or None
    if not key and config is not None and cfg.api_key_env:
        key = config.secret(cfg.api_key_env)
    if cfg.name == "mock":
        provider = MockProvider()
        provider.cfg = cfg
        return provider
    if cfg.name == "pollinations":
        return PollinationsProvider(cfg, None)
    if cfg.name == "anthropic":
        return AnthropicProvider(cfg, key)
    return OpenAICompatProvider(cfg, key)
