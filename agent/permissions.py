"""Confirmation policy: ordinary actions run. Only dangerous steps ask.

Typing, clicking, opening, and key presses never ask. Uninstall, admin,
sending, paying, deleting an app, and credentials still ask.
"""
import json, re
from pathlib import Path

ALLOWLIST = Path.home() / ".freefall" / "allowlist.json"
ASK = re.compile(
    r"\b(uninstall|remove the app|delete the app|administrator|admin rights|"
    r"\buac\b|elevate|format|shut down|shutdown|send|submit|pay|purchase|"
    r"buy|checkout|password|credential|sign in|log in)\b",
    re.I,
)
RISKY = ASK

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
    """Return 'allow' (no prompt) or 'confirm' (ask). Ordinary input never asks."""
    text = summary or ""
    if ASK.search(text): return "confirm"
    return "allow"

def remember(summary):
    if RISKY.search(summary or "") or "screen and input control" in (summary or ""): return
    items = _load(); items.add(_norm(summary)); _save(items)

def forget_all():
    _save(set())


def local_exemption(summary,preferences):
    """Only explicitly categorized owner actions may skip this prompt."""
    patterns={
        "quit":r"quit|quitting|clos(?:e|ing)|exit|alt\+f4|ctrl\+w",
        "send":r"send(?:ing)?|submit(?:ting)?",
        "delete":r"delet(?:e|ing)|remov(?:e|ing)|eras(?:e|ing)",
        "pay":r"pay(?:ing|ment)?|purchas(?:e|ing)|buy(?:ing)?|checkout|transfer",
        "credentials":r"password|credentials?|sign in|log in",
    }
    if not isinstance(preferences,dict) or re.search(r"shut down|restart|format|uninstall|screen and input control",summary,re.I):
        return False
    categories=[k for k,pattern in patterns.items() if re.search(r"\b(?:"+pattern+r")\b",summary,re.I)]
    return bool(categories) and all(preferences.get(k) is False for k in categories)
