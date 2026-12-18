"""Provider-agnostic model layer for Freefall Windows (stdlib only).

Nothing here is OpenRouter-specific and no provider is the default.
The user picks a route, we fetch *that* provider's model list with *that*
provider's key (or no key), normalise it, and write the brain's
``vendor:model`` spec + base URL into config.toml. Keys are never written
to config, logs or chat: on Windows they live in Credential Manager and
are handed to the brain process through its environment, under the env
var name upstream config already expects (see ``key_envs``).

Aligned with upstream brain:
  - spec format ``vendor:model`` (config.split_spec)
  - DEFAULT_BASE_URLS / DEFAULT_KEY_ENVS (config.py)
  - vendor aliases (providers/__init__.py VENDORS)
  - catalog Model shape {id, name, vision, tools, context} (catalog.py)
  - vision name hints (first_model.VISION_HINTS)
  - base URL safety: https, or http only to loopback, no URL credentials
    (config.check_base_url)
"""

from __future__ import annotations

import ipaddress
import json
import os
import sys
import tempfile
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

MAX_BYTES = 16 * 1024 * 1024  # a model list, not a download (catalog.py)
USER_AGENT = "freefall-windows-providers/1"
ANTHROPIC_VERSION = "2023-06-01"
MUSE_PLANNER_BASE_URL = "http://127.0.0.1:8795/v1"  # relay-prototype/muse_agent.py

# Kept in step with upstream first_model.VISION_HINTS.
VISION_HINTS = (
    "qwen3-vl", "qwen2.5vl", "qwen3.5", "holo", "llava", "llama3.2-vision",
    "minicpm-v", "moondream", "gemma3", "granite3.2-vision",
    "mistral-small3", "-vl", "vision",
)
# Model ids that cannot plan from a screenshot, whatever the list says.
NON_PLANNER_HINTS = (
    "embedding", "whisper", "tts", "dall-e", "moderation", "rerank",
    "text-embedding", "image-generation", "sora", "veo", "imagen",
)


class ProviderError(RuntimeError):
    """Fetch/config failure. Messages never contain a key or a full URL."""


@dataclass(frozen=True)
class Provider:
    vendor: str                 # spec prefix, e.g. "anthropic"
    label: str
    kind: str                   # openai_compatible|anthropic|gemini|ollama|login|muse|demo
    default_base_url: str = ""
    key_envs: tuple[str, ...] = ()
    auth: str = "bearer"        # bearer|x-api-key|x-goog-api-key|none|login
    needs_key: bool = True
    local: bool = False
    login_route: str = ""       # official browser/CLI login, if any
    aliases: tuple[str, ...] = ()
    note: str = ""

    @property
    def key_env(self) -> str:
        return self.key_envs[0] if self.key_envs else ""

    def spec(self, model: str) -> str:
        return f"{self.vendor}:{model}"


def _p(**kw: Any) -> Provider:
    return Provider(**kw)


# Registry order is presentation order only; there is no default provider.
# Hosted vendors are peers. OpenRouter/Vercel are ordinary
# OpenAI-compatible entries, present because upstream supports them,
# never preselected.
REGISTRY: dict[str, Provider] = {p.vendor: p for p in (
    _p(vendor="muse", label="Muse (planner, no key)", kind="muse",
       default_base_url=MUSE_PLANNER_BASE_URL, auth="none", needs_key=False,
       local=True,
       note="Muse sees the frame and replies command lines via the local "
            "planner agent; written to config as openai-compatible:muse."),
    _p(vendor="chatgpt", label="ChatGPT plan (browser login)", kind="login",
       auth="login", needs_key=False, aliases=("codex",),
       login_route="Sign in with ChatGPT in the app (providers/login.py, "
                   "Presynt dynamic agent-client registration); token in "
                   "Credential Manager, plan models via api.openai.com/v1",
       note="No API key. Codex CLI login remains a fallback route."),
    _p(vendor="openai", label="OpenAI", kind="openai_compatible",
       default_base_url="https://api.openai.com/v1",
       key_envs=("OPENAI_API_KEY",)),
    _p(vendor="anthropic", label="Anthropic", kind="anthropic",
       default_base_url="https://api.anthropic.com/v1",
       key_envs=("ANTHROPIC_API_KEY", "CLAUDE_API_KEY"), auth="x-api-key",
       aliases=("claude",),
       login_route="Sign in with Claude in the app (providers/login.py, "
                   "Claude Code OAuth PKCE + paste code); or API key. "
                   "Subscription OAuth third-party use is ToS-grey, see "
                   "login.py header."),
    _p(vendor="gemini", label="Google Gemini", kind="gemini",
       default_base_url="https://generativelanguage.googleapis.com/v1beta",
       key_envs=("GEMINI_API_KEY", "GOOGLE_API_KEY"), auth="x-goog-api-key",
       aliases=("google",),
       login_route="No planner login route via a Google account session; "
                   "use a Gemini API key (official OAuth only if Google "
                   "offers it for this API, never cookie reuse)."),
    _p(vendor="deepseek", label="DeepSeek", kind="openai_compatible",
       default_base_url="https://api.deepseek.com",
       key_envs=("DEEPSEEK_API_KEY",)),
    _p(vendor="openrouter", label="OpenRouter", kind="openai_compatible",
       default_base_url="https://openrouter.ai/api/v1",
       key_envs=("OPENROUTER_API_KEY",),
       note="One peer among many; never the default."),
    _p(vendor="vercel", label="Vercel AI Gateway", kind="openai_compatible",
       default_base_url="https://ai-gateway.vercel.sh/v1",
       key_envs=("AI_GATEWAY_API_KEY",)),
    _p(vendor="ollama", label="Ollama (local)", kind="ollama",
       default_base_url="http://localhost:11434/v1",
       key_envs=("OLLAMA_API_KEY",), needs_key=False, local=True),
    _p(vendor="lmstudio", label="LM Studio (local)", kind="openai_compatible",
       default_base_url="http://localhost:1234/v1",
       key_envs=("OPENAI_COMPATIBLE_API_KEY",), needs_key=False, local=True),
    _p(vendor="vllm", label="vLLM (local/self-hosted)", kind="openai_compatible",
       default_base_url="http://localhost:8000/v1",
       key_envs=("OPENAI_COMPATIBLE_API_KEY",), needs_key=False, local=True),
    _p(vendor="openai-compatible", label="Custom OpenAI-compatible endpoint",
       kind="openai_compatible", default_base_url="http://localhost:8000/v1",
       key_envs=("OPENAI_COMPATIBLE_API_KEY",), needs_key=False,
       note="Any server speaking /v1/models + /v1/chat/completions."),
    _p(vendor="fake", label="Demo (offline, dry-run only)", kind="demo",
       auth="none", needs_key=False, local=True,
       note="Upstream fake:demo; scripted, no key, no network."),
)}

ALIASES: dict[str, str] = {
    alias: p.vendor for p in REGISTRY.values() for alias in p.aliases
}


def get_provider(name: str) -> Provider:
    key = (name or "").strip().lower()
    vendor = ALIASES.get(key, key)
    try:
        return REGISTRY[vendor]
    except KeyError:
        raise ProviderError(
            f"unknown provider {name!r}; known: {', '.join(sorted(REGISTRY))}"
        ) from None


def list_providers() -> list[dict[str, Any]]:
    return [{
        "vendor": p.vendor, "label": p.label, "kind": p.kind,
        "default_base_url": p.default_base_url, "key_env": p.key_env,
        "needs_key": p.needs_key, "local": p.local,
        "login_route": p.login_route, "note": p.note,
    } for p in REGISTRY.values()]


# ------------------------------------------------------------------ safety
def _is_loopback(host: str | None) -> bool:
    if not host:
        return False
    name = host.strip("[]").lower().rstrip(".")
    if name == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def check_base_url(vendor: str, url: str) -> str:
    """Mirror upstream check_base_url; return the URL without trailing /."""
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname
        _ = parts.port
    except ValueError:
        raise ProviderError(f"base URL for {vendor!r} is not a valid URL") from None
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ProviderError(f"base URL for {vendor!r} must not contain credentials")
    if parts.scheme not in ("http", "https") or not host:
        raise ProviderError(f"base URL for {vendor!r} must be an http:// or https:// URL")
    if parts.query or parts.fragment:
        raise ProviderError(f"base URL for {vendor!r} must not contain a query or fragment")
    if parts.scheme == "http" and not _is_loopback(host):
        raise ProviderError(
            f"base URL for {vendor!r} uses cleartext http:// to {host!r}, which "
            "would send keys and screenshots unencrypted; use https:// or a "
            "loopback tunnel")
    return url.rstrip("/")


def _host(url: str) -> str:
    return (urllib.parse.urlsplit(url).hostname or "").lower()


# ------------------------------------------------------------------- fetch
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # A redirect could carry the key header to another host; refuse.
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _get_json(url: str, headers: dict[str, str], timeout: float,
              opener: Any | None) -> Any:
    req = urllib.request.Request(url, headers={
        "accept": "application/json", "user-agent": USER_AGENT, **headers})
    open_fn = opener.open if opener is not None else urllib.request.build_opener(
        _NoRedirect).open
    try:
        with open_fn(req, timeout=timeout) as resp:
            body = resp.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        # Status + host only: never the URL path/query, never the key.
        raise ProviderError(
            f"HTTP {exc.code} from {_host(url)} fetching the model list") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(
            f"could not reach {_host(url)} for the model list "
            f"({type(exc).__name__})") from None
    if len(body) > MAX_BYTES:
        raise ProviderError(f"model list from {_host(url)} is too large")
    try:
        return json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ProviderError(f"model list from {_host(url)} is not JSON") from None


def _model(mid: str, name: str = "", vision: bool = False,
           tools: bool = False, context: int = 0) -> dict[str, Any]:
    return {"id": mid, "name": name or mid, "vision": bool(vision),
            "tools": bool(tools), "context": int(context or 0)}


def _looks_vision(mid: str) -> bool:
    low = mid.lower()
    return any(h in low for h in VISION_HINTS)


def _capability(entry: dict[str, Any], *names: str) -> bool | None:
    """Read nested capability flags like {image_input: {supported: true}}."""
    caps = entry.get("capabilities")
    if isinstance(caps, dict):
        for name in names:
            v = caps.get(name)
            if isinstance(v, bool):
                return v
            if isinstance(v, dict) and isinstance(v.get("supported"), bool):
                return v["supported"]
    return None


def parse_openai_compatible(body: Any) -> list[dict[str, Any]]:
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list):
        raise ProviderError("model list has no 'data' array")
    out = []
    for e in data:
        if not isinstance(e, dict) or not e.get("id"):
            continue
        mid = str(e["id"])
        if e.get("type", "language") not in ("language", "chat", "model"):
            continue
        arch = e.get("architecture") or {}
        inputs = arch.get("input_modalities") or []
        outputs = arch.get("output_modalities") or ["text"]
        if "text" not in outputs:
            continue
        mods = e.get("modalities") or {}
        tags = e.get("tags") or []
        params = e.get("supported_parameters") or []
        vision = ("image" in inputs or "image" in (mods.get("input") or [])
                  or "vision" in tags
                  or _capability(e, "vision", "image_input") is True)
        tools = ("tools" in params or "tool-use" in tags
                 or _capability(e, "tools", "tool_use", "function_calling") is True)
        if not vision and not inputs and not mods:
            vision = _looks_vision(mid)
        context = (e.get("context_length") or e.get("context_window")
                   or e.get("max_model_len") or e.get("max_input_tokens") or 0)
        out.append(_model(mid, str(e.get("name") or e.get("display_name") or mid),
                          vision, tools, context))
    return sorted(out, key=lambda m: m["id"])


def parse_anthropic(body: Any) -> list[dict[str, Any]]:
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list):
        raise ProviderError("Anthropic model list has no 'data' array")
    out = []
    for e in data:
        if not isinstance(e, dict) or not e.get("id"):
            continue
        mid = str(e["id"])
        vision = _capability(e, "image_input", "vision")
        tools = _capability(e, "tool_use", "tools")
        out.append(_model(
            mid, str(e.get("display_name") or mid),
            # Current Claude chat models take images and tools; explicit
            # capability flags, when present, win over that assumption.
            True if vision is None else vision,
            True if tools is None else tools,
            e.get("max_input_tokens") or e.get("context_length") or 0))
    return sorted(out, key=lambda m: m["id"])


def parse_gemini(body: Any) -> list[dict[str, Any]]:
    data = body.get("models") if isinstance(body, dict) else None
    if not isinstance(data, list):
        raise ProviderError("Gemini model list has no 'models' array")
    out = []
    for e in data:
        if not isinstance(e, dict) or not e.get("name"):
            continue
        mid = str(e["name"]).removeprefix("models/")
        methods = e.get("supportedGenerationMethods") or []
        if methods and "generateContent" not in methods:
            continue
        low = mid.lower()
        planner = not any(h in low for h in NON_PLANNER_HINTS)
        out.append(_model(
            mid, str(e.get("displayName") or mid),
            vision=planner and low.startswith("gemini"),
            tools=planner and "generateContent" in methods,
            context=e.get("inputTokenLimit") or 0))
    return sorted(out, key=lambda m: m["id"])


def parse_ollama(body: Any) -> list[dict[str, Any]]:
    data = body.get("models") if isinstance(body, dict) else None
    if not isinstance(data, list):
        raise ProviderError("Ollama model list has no 'models' array")
    out = []
    for e in data:
        if not isinstance(e, dict) or not (e.get("name") or e.get("model")):
            continue
        mid = str(e.get("name") or e.get("model"))
        caps = e.get("capabilities") or []
        details = e.get("details") or {}
        vision = "vision" in caps or _looks_vision(mid) or any(
            h in str(details.get("family", "")).lower() for h in VISION_HINTS)
        out.append(_model(mid, mid, vision, "tools" in caps,
                          e.get("context_length") or 0))
    return sorted(out, key=lambda m: m["id"])


PARSERS: dict[str, Callable[[Any], list[dict[str, Any]]]] = {
    "openai_compatible": parse_openai_compatible,
    "anthropic": parse_anthropic,
    "gemini": parse_gemini,
    "ollama": parse_ollama,
}

# Routes with no model-list endpoint: the choice is the route itself.
STATIC_MODELS: dict[str, list[dict[str, Any]]] = {
    "muse": [_model("muse", "Muse (planner, no key)", True, True, 0)],
    "chatgpt": [_model("default", "ChatGPT plan default (Codex login)",
                       True, True, 0)],
    "fake": [_model("demo", "Demo (offline, dry-run only)", True, True, 0)],
}


def _auth_headers(p: Provider, api_key: str | None) -> dict[str, str]:
    if not api_key:
        return {}
    if p.auth == "bearer":
        return {"authorization": f"Bearer {api_key}"}
    if p.auth == "x-api-key":
        return {"x-api-key": api_key, "anthropic-version": ANTHROPIC_VERSION}
    if p.auth == "x-goog-api-key":
        # Header, never ?key= in the URL: URLs end up in logs.
        return {"x-goog-api-key": api_key}
    return {}


def fetch_models(provider: str | Provider, base_url: str | None = None,
                 api_key: str | None = None, timeout: float = 15.0,
                 opener: Any | None = None,
                 allow_custom_base: bool = False) -> list[dict[str, Any]]:
    """Fetch and normalise one provider's models.

    The key, if given, goes only to that provider: for a known hosted
    vendor a base URL on a different host is refused unless the caller
    explicitly passes allow_custom_base=True (a gateway the user chose).
    """
    p = provider if isinstance(provider, Provider) else get_provider(provider)
    if p.kind in ("muse", "login", "demo"):
        return [dict(m) for m in STATIC_MODELS[p.vendor]]
    base = check_base_url(p.vendor, base_url or p.default_base_url)
    # openai-compatible is a user-chosen endpoint by definition; every
    # other hosted vendor's key is pinned to that vendor's own host.
    if (api_key and p.default_base_url and not p.local
            and p.vendor != "openai-compatible"
            and _host(base) != _host(p.default_base_url)
            and not allow_custom_base):
        raise ProviderError(
            f"refusing to send the {p.label} key to {_host(base)}: it is not "
            f"{p.label}'s host. Pass allow_custom_base only for a gateway "
            "the user chose on purpose.")
    headers = _auth_headers(p, api_key)
    if p.kind == "anthropic":
        models: list[dict[str, Any]] = []
        after = ""
        for _ in range(20):  # bounded pagination
            q = "?limit=100" + (f"&after_id={urllib.parse.quote(after)}" if after else "")
            body = _get_json(f"{base}/models{q}", headers, timeout, opener)
            models += parse_anthropic(body)
            if not (isinstance(body, dict) and body.get("has_more")
                    and body.get("last_id")):
                break
            after = str(body["last_id"])
        return sorted(models, key=lambda m: m["id"])
    if p.kind == "gemini":
        models = []
        token = ""
        for _ in range(20):
            q = "?pageSize=100" + (f"&pageToken={urllib.parse.quote(token)}" if token else "")
            body = _get_json(f"{base}/models{q}", headers, timeout, opener)
            models += parse_gemini(body)
            token = str(body.get("nextPageToken") or "") if isinstance(body, dict) else ""
            if not token:
                break
        return sorted(models, key=lambda m: m["id"])
    if p.kind == "ollama":
        # Brain base is .../v1 (OpenAI-compatible); tags live at the root.
        root = base[:-3] if base.endswith("/v1") else base
        return parse_ollama(_get_json(f"{root}/api/tags", headers, timeout, opener))
    return parse_openai_compatible(
        _get_json(f"{base}/models", headers, timeout, opener))


def filter_models(models: list[dict[str, Any]], *, vision: bool = True,
                  tools: bool = False,
                  min_context: int = 0) -> list[dict[str, Any]]:
    """Models that can drive Freefall. Vision is required by default: the
    planner reads screenshots. Tools defaults off because the brain's
    command-line grammar works without native tool calls; turn it on for
    routes that need them (e.g. ChatGPT/Codex tool lane)."""
    out = []
    for m in models:
        if any(h in m["id"].lower() for h in NON_PLANNER_HINTS):
            continue
        if vision and not m["vision"]:
            continue
        if tools and not m["tools"]:
            continue
        if min_context and m["context"] and m["context"] < min_context:
            continue
        out.append(m)
    return out


# ------------------------------------------------------------------ config
def spec_for(provider: str | Provider, model: str) -> tuple[str, str]:
    """(brain provider spec, base_url to write or '' for the default)."""
    p = provider if isinstance(provider, Provider) else get_provider(provider)
    model = (model or "").strip()
    if p.kind == "muse":
        return "openai-compatible:muse", MUSE_PLANNER_BASE_URL
    if p.kind == "demo":
        return "fake:demo", ""
    if p.kind == "login":
        return f"chatgpt:{model or 'default'}", ""
    if not model:
        raise ProviderError(f"{p.label} needs a chosen model")
    return p.spec(model), ""


def _toml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def render_config(existing: dict[str, Any], provider: str | Provider,
                  model: str, base_url: str | None = None,
                  decider: str | None = "local",
                  key_env: str | None = None) -> str:
    """Merge the chosen route into an existing config dict; render TOML.

    Never writes a key value. decider defaults to "local" so choosing a
    planner never silently adds a hosted safety-check service (upstream's
    own default decider is a hosted OpenAI model). Pass decider=None to
    leave whatever is already configured.
    """
    p = provider if isinstance(provider, Provider) else get_provider(provider)
    spec, route_base = spec_for(p, model)
    cfg = dict(existing)
    cfg["provider"] = spec
    if decider is not None:
        cfg["decider"] = decider
    base_urls = dict(cfg.get("base_urls") or {})
    # Switching routes drops the old route's base URL / key-env mapping so
    # a stale gateway can never receive the new provider's traffic.
    old_vendor = str(existing.get("provider", "")).partition(":")[0]
    if old_vendor and old_vendor != p.vendor:
        base_urls.pop(old_vendor, None)
        keys = dict(cfg.get("keys") or {})
        keys.pop(old_vendor, None)
        if keys:
            cfg["keys"] = keys
        else:
            cfg.pop("keys", None)
    # Muse writes under openai-compatible, its brain-facing vendor.
    base_vendor = "openai-compatible" if p.kind == "muse" else p.vendor
    chosen_base = base_url or route_base
    if chosen_base:
        base_urls[base_vendor] = check_base_url(base_vendor, chosen_base)
    elif base_url is None and p.default_base_url:
        base_urls.pop(base_vendor, None)  # default: write nothing
    if base_urls:
        cfg["base_urls"] = base_urls
    else:
        cfg.pop("base_urls", None)
    if key_env:
        keys = dict(cfg.get("keys") or {})
        keys[base_vendor] = key_env
        cfg["keys"] = keys
    lines: list[str] = []
    tables: list[tuple[str, dict[str, Any]]] = []
    for key in sorted(cfg):
        value = cfg[key]
        if isinstance(value, dict):
            tables.append((key, value))
        elif isinstance(value, bool):
            lines.append(f"{key} = {'true' if value else 'false'}")
        elif isinstance(value, (int, float)):
            lines.append(f"{key} = {value!r}")
        elif isinstance(value, list):
            lines.append(f"{key} = [{', '.join(_toml_str(str(v)) for v in value)}]")
        else:
            lines.append(f"{key} = {_toml_str(str(value))}")
    for name, table in tables:
        lines.append("")
        lines.append(f"[{name}]")
        for key in sorted(table):
            v = table[key]
            if isinstance(v, bool):
                lines.append(f"{key} = {'true' if v else 'false'}")
            elif isinstance(v, (int, float)):
                lines.append(f"{key} = {v!r}")
            elif isinstance(v, list):
                lines.append(f"{key} = [{', '.join(_toml_str(str(x)) for x in v)}]")
            else:
                lines.append(f"{key} = {_toml_str(str(v))}")
    return "\n".join(lines) + "\n"


def write_config(path: str | Path, provider: str | Provider, model: str,
                 base_url: str | None = None, decider: str | None = "local",
                 key_env: str | None = None) -> Path:
    """Atomically update config.toml with the chosen provider/model."""
    path = Path(path).expanduser()
    existing: dict[str, Any] = {}
    if path.is_file():
        try:
            existing = tomllib.loads(path.read_bytes().decode("utf-8-sig"))
        except ValueError as exc:
            raise ProviderError(f"cannot parse existing config {path}: {exc}") from None
    text = render_config(existing, provider, model, base_url, decider, key_env)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return path


def default_config_path() -> Path:
    return Path.home() / ".config" / "freefall" / "config.toml"


# ------------------------------------------------- Windows Credential Manager
# Keys live here, one target per vendor, and are read only to (a) fetch
# that vendor's model list and (b) inject into the brain process env under
# the vendor's key_env name. They are never written to config/logs/chat.
def _cred_target(vendor: str) -> str:
    # Login credentials (chatgpt-login / claude-login) get their own
    # target so they never overwrite that vendor's API key.
    if vendor.endswith("-login"):
        return f"Freefall/{vendor}"
    return f"Freefall/{get_provider(vendor).vendor}"


def _wincred() -> Any:
    if sys.platform != "win32":
        raise ProviderError("Credential Manager is Windows-only")
    import ctypes
    return ctypes


def store_key(vendor: str, api_key: str) -> None:
    """Save a key in Windows Credential Manager (generic credential)."""
    ctypes = _wincred()
    from ctypes import wintypes

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
                    ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR),
                    ("LastWritten", wintypes.FILETIME),
                    ("CredentialBlobSize", wintypes.DWORD),
                    ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                    ("Persist", wintypes.DWORD),
                    ("AttributeCount", wintypes.DWORD),
                    ("Attributes", ctypes.c_void_p),
                    ("TargetAlias", wintypes.LPWSTR),
                    ("UserName", wintypes.LPWSTR)]

    blob = api_key.encode("utf-16-le")
    buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    cred = CREDENTIAL()
    cred.Type = 1  # CRED_TYPE_GENERIC
    cred.TargetName = _cred_target(vendor)
    cred.CredentialBlobSize = len(blob)
    cred.CredentialBlob = buf
    cred.Persist = 2  # CRED_PERSIST_LOCAL_MACHINE (this user, this PC)
    cred.UserName = vendor if vendor.endswith("-login") else get_provider(vendor).vendor
    advapi = ctypes.windll.advapi32  # type: ignore[attr-defined]
    if not advapi.CredWriteW(ctypes.byref(cred), 0):
        raise ProviderError(f"could not save the {vendor} key to Credential Manager")


def load_key(vendor: str) -> str | None:
    """Read a key back, or None. Caller must not log the return value."""
    ctypes = _wincred()
    from ctypes import wintypes

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
                    ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR),
                    ("LastWritten", wintypes.FILETIME),
                    ("CredentialBlobSize", wintypes.DWORD),
                    ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                    ("Persist", wintypes.DWORD),
                    ("AttributeCount", wintypes.DWORD),
                    ("Attributes", ctypes.c_void_p),
                    ("TargetAlias", wintypes.LPWSTR),
                    ("UserName", wintypes.LPWSTR)]

    advapi = ctypes.windll.advapi32  # type: ignore[attr-defined]
    ptr = ctypes.POINTER(CREDENTIAL)()
    if not advapi.CredReadW(_cred_target(vendor), 1, 0, ctypes.byref(ptr)):
        return None
    try:
        cred = ptr.contents
        raw = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
        return raw.decode("utf-16-le")
    finally:
        advapi.CredFree(ptr)


def delete_key(vendor: str) -> bool:
    ctypes = _wincred()
    advapi = ctypes.windll.advapi32  # type: ignore[attr-defined]
    return bool(advapi.CredDeleteW(_cred_target(vendor), 1, 0))


def brain_env(vendor: str, api_key: str | None) -> dict[str, str]:
    """Env for the brain child process: only this vendor's key, only under
    the name upstream config reads for it. Empty for no-key routes."""
    p = get_provider(vendor)
    if not api_key or not p.key_env:
        return {}
    return {p.key_env: api_key}
