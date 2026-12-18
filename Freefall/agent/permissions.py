"""Confirmation policy: routine actions never nag, risky ones always ask.

Opening/launching apps or sites is routine and auto-allowed. Sending,
deleting, paying, entering credentials, quitting/closing always confirm.
Any other approved prompt is remembered (persisted allowlist) so the
same action is not asked again.
"""
import json, re
from pathlib import Path

ALLOWLIST = Path.home() / ".freefall" / "allowlist.json"
RISKY = re.compile(r"\b(delete|remove|erase|send|submit|pay|purchase|buy|checkout|"
                   r"password|credential|sign in|log in|quit|close|shut down|"
                   r"restart|format|uninstall|transfer)\b", re.I)
ROUTINE = re.compile(r"^\s*(open|launch|start|go to|visit|switch to|focus|"
                     r"bring .* to (the )?front)\b", re.I)

def _norm(text): return " ".join((text or "").lower().split())[:200]

def _load():
    try: return set(json.loads(ALLOWLIST.read_text()).get("allow", []))
    except Exception: return set()

def _save(items):
    ALLOWLIST.parent.mkdir(parents=True, exist_ok=True)
    tmp = ALLOWLIST.with_suffix(".tmp")
    tmp.write_text(json.dumps({"allow": sorted(items)}))
    tmp.replace(ALLOWLIST)

def classify(summary):
    """Return 'allow' (no prompt), 'confirm' (ask), never auto-allow risky."""
    text = summary or ""
    if RISKY.search(text): return "confirm"
    if ROUTINE.search(text): return "allow"
    if _norm(text) in _load(): return "allow"
    return "confirm"

def remember(summary):
    if RISKY.search(summary or "") or "screen and input control" in (summary or ""): return
    items = _load(); items.add(_norm(summary)); _save(items)

def forget_all():
    _save(set())
