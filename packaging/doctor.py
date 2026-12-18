"""Freefall Windows doctor prototype (stdlib only).

Check registry + probes. A probe returns a Result; probes are injectable
so tests (and the shell UI) can run the whole registry against fakes.
Rules: never read or print a secret value (presence only), never capture
screen/mic content, every failure carries a plain-word fix.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

OK, WARN, FAIL, SKIP = "ok", "warn", "fail", "skip"


@dataclass
class Result:
    status: str
    detail: str = ""
    fix: str = ""


@dataclass
class Check:
    id: str
    title: str
    category: str
    probe: Callable[[], Result]
    required: bool = True  # required fail -> exit 1; optional fail -> warn overall


@dataclass
class Report:
    results: list[dict] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        return 1 if any(r["status"] == FAIL and r["required"] for r in self.results) else 0

    def to_json(self) -> str:
        return json.dumps({"exit_code": self.exit_code, "checks": self.results}, indent=1)

    def to_text(self) -> str:
        icon = {OK: "ok  ", WARN: "warn", FAIL: "FAIL", SKIP: "skip"}
        lines = []
        for r in self.results:
            lines.append(f"[{icon[r['status']]}] {r['title']}: {r['detail']}")
            if r["fix"] and r["status"] in (WARN, FAIL):
                lines.append(f"       fix: {r['fix']}")
        return "\n".join(lines)


def run_checks(checks: list[Check], overrides: dict[str, Callable[[], Result]] | None = None) -> Report:
    overrides = overrides or {}
    report = Report()
    for check in checks:
        probe = overrides.get(check.id, check.probe)
        try:
            res = probe()
        except Exception as exc:  # a broken probe is a finding, not a crash
            res = Result(FAIL, f"probe error: {type(exc).__name__}", "report this doctor bug")
        report.results.append({
            "id": check.id, "title": check.title, "category": check.category,
            "status": res.status, "detail": res.detail, "fix": res.fix,
            "required": check.required,
        })
    return report


# --- real probes (safe, read-only, presence-only for secrets) -------------

INSTALL = Path(os.environ.get("FREEFALL_INSTALL", r"C:\Program Files\Freefall"))
CONFIG = Path.home() / ".config" / "freefall" / "config.toml"
MODELS = Path(os.environ.get("FREEFALL_MODELS_DIR", Path.home() / ".freefall" / "models"))
KEY_ENVS = ["OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY",
            "DEEPSEEK_API_KEY", "OPENROUTER_API_KEY"]


def _exists(path: Path, what: str, fix: str) -> Result:
    return Result(OK, f"{what} present") if path.exists() else Result(FAIL, f"{what} missing", fix)


def probe_os() -> Result:
    if platform.system() != "Windows":
        return Result(SKIP, f"not Windows ({platform.system()}); laptop-only check")
    rel = platform.release()
    return Result(OK, f"Windows {rel}") if rel in ("10", "11") else \
        Result(WARN, f"Windows {rel}", "Freefall is tested on Windows 10/11")


def probe_brain_port(port: int = 8765) -> Result:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return Result(OK, f"brain listening on 127.0.0.1:{port}")
    except OSError:
        return Result(WARN, "brain not listening", "start Freefall from the Start menu")


def probe_config() -> Result:
    if not CONFIG.exists():
        return Result(WARN, "no config.toml; defaults apply (demo/local planner)",
                      "pick a model in onboarding or Settings")
    text = CONFIG.read_text(errors="replace")
    provider = next((ln.split("=", 1)[1].strip().strip('"')
                     for ln in text.splitlines() if ln.strip().startswith("provider")), "")
    return Result(OK, f"config present, provider={provider or 'default'}") \
        if provider else Result(WARN, "config present, no provider named",
                                 "name a planner in Settings > Models")


def probe_key_presence() -> Result:
    # Presence only. Values are never read into output.
    present = [name for name in KEY_ENVS if os.environ.get(name)]
    if present:
        return Result(OK, "provider key present in environment: " + ", ".join(present))
    return Result(WARN, "no provider key in environment",
                  "fine for Muse planner / local / demo; otherwise add a key in Settings")


def probe_credential_manager() -> Result:
    if platform.system() != "Windows":
        return Result(SKIP, "Windows Credential Manager check is laptop-only")
    return Result(SKIP, "shell checks 'Freefall/*' targets via CredRead presence only")


def probe_models() -> Result:
    if not MODELS.exists() or not any(MODELS.iterdir()):
        return Result(WARN, "no local speech model downloaded",
                      "optional: Settings > Voice > download local model")
    names = sorted(p.name for p in MODELS.iterdir())
    return Result(OK, "local models: " + ", ".join(names[:5]))


def probe_tailscale() -> Result:
    exe = shutil.which("tailscale")
    return Result(OK, "tailscale CLI present") if exe else \
        Result(WARN, "tailscale not found", "only needed for the private Muse link")


def probe_disk() -> Result:
    free_gb = shutil.disk_usage(Path.home()).free / 1e9
    return Result(OK, f"{free_gb:.0f} GB free") if free_gb > 2 else \
        Result(WARN, f"{free_gb:.1f} GB free", "local speech models need 0.3-1.1 GB")


def _skip(detail: str) -> Callable[[], Result]:
    return lambda: Result(SKIP, detail)


def default_checks() -> list[Check]:
    reinstall = "reinstall Freefall from the signed MSI"
    return [
        Check("os", "Windows version", "system", probe_os),
        Check("arch", "CPU architecture", "system",
              lambda: Result(OK, platform.machine()) if "64" in platform.machine()
              else Result(FAIL, platform.machine(), "Freefall ships x64 only")),
        Check("install", "Install folder", "install",
              lambda: _exists(INSTALL, "install folder", reinstall)),
        Check("client", "freefall-windows client", "install",
              lambda: _exists(INSTALL / "bin" / "freefall-windows.exe", "client", reinstall)),
        Check("shell", "Freefall shell app", "install",
              lambda: _exists(INSTALL / "Freefall.exe", "shell", reinstall)),
        Check("brain-python", "Bundled brain Python", "install",
              lambda: _exists(INSTALL / "brain" / "python" / "python.exe", "brain python", reinstall)),
        Check("brain-port", "Brain reachable", "brain", probe_brain_port, required=False),
        Check("brain-handshake", "Brain owner handshake", "brain",
              _skip("verified live by the client each session (HMAC, token never sent)"),
              required=False),
        Check("config", "Config and planner provider", "models", probe_config, required=False),
        Check("key-presence", "Provider key presence (value never read)", "models",
              probe_key_presence, required=False),
        Check("credential-manager", "Credential Manager entries", "models",
              probe_credential_manager, required=False),
        Check("local-stt", "Local speech model files", "voice", probe_models, required=False),
        Check("mic", "Microphone device", "voice",
              _skip("shell enumerates WASAPI capture devices; no audio is recorded"),
              required=False),
        Check("mic-permission", "Microphone permission", "voice",
              _skip("shell reads the Windows mic privacy setting"), required=False),
        Check("displays", "Displays and DPI", "display",
              _skip("client enumerates monitors, per-monitor DPI v2"), required=False),
        Check("capture", "Screen capture availability", "display",
              _skip("Windows.Graphics.Capture probe runs in the client, frame discarded"),
              required=False),
        Check("tailscale", "Tailscale (private Muse link)", "remote",
              probe_tailscale, required=False),
        Check("relay", "Relay reachable", "remote",
              _skip("outbound WSS probe once a relay is paired; nothing inbound"),
              required=False),
        Check("firewall", "Firewall rules", "remote",
              _skip("no inbound rule needed; agent dials out. Private-network allow only"),
              required=False),
        Check("disk", "Free disk space", "system", probe_disk, required=False),
        Check("signature", "Installer/app signature", "install",
              _skip("shell verifies Authenticode signer matches the release publisher"),
              required=False),
        Check("update", "Update channel", "install",
              _skip("signed manifest check; updates never install without consent"),
              required=False),
    ]


def fake_overrides() -> dict[str, Callable[[], Result]]:
    """Demo/test world: everything healthy except mic permission off."""
    healthy = {c.id: (lambda: Result(OK, "fake ok")) for c in default_checks()}
    healthy["mic-permission"] = lambda: Result(
        WARN, "microphone access is off for desktop apps",
        "Windows Settings > Privacy > Microphone")
    return healthy


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Freefall doctor")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--fake", action="store_true", help="run against fake probes (demo)")
    args = ap.parse_args(argv)
    report = run_checks(default_checks(), fake_overrides() if args.fake else None)
    print(report.to_json() if args.json else report.to_text())
    return report.exit_code


if __name__ == "__main__":
    sys.exit(main())
