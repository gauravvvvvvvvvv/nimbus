"""Turn spoken text into desktop steps. Unknown steps stay with the brain."""
import ctypes
import os
import re
import time
from pathlib import Path
from urllib.parse import quote_plus

from ctypes import wintypes

_VERB = (
    r"(?:please\s+)?"
    r"(?:start typing|start writing|start the video|stop the video|"
    r"stop listening|mute the microphone|leave|"
    r"select all|switch to|go back to|look up|search for|"
    r"a blank line|a new line|a new paragraph|blank line|new line|"
    r"open|launch|type|write|search|find|play|click|press|scroll|"
    r"copy|paste|save|close|focus|go to|mute|stop)"
)

_UNSAFE = re.compile(
    r"cursor|visual studio|grok build|grok|chatgpt|claude|agent host|nimbus native",
    re.I,
)

_FOLDERS = {
    "downloads": "Downloads",
    "desktop": "Desktop",
    "documents": "Documents",
    "pictures": "Pictures",
    "music": "Music",
    "videos": "Videos",
}

_VK = {
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12,
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
    "space": 0x20, "down": 0x28, "up": 0x26, "f4": 0x73, "equals": 0xBB,
}


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def spoken_bits(text):
    s = re.sub(r"^(?:please|hey nimbus|nimbus)\s+", "", (text or "").strip(), flags=re.I)
    s = re.sub(r"\byou tube\b", "youtube", s, flags=re.I)
    s = re.sub(r"\bnote pad\b", "notepad", s, flags=re.I)
    return s.strip().rstrip(".!")


def clauses(text):
    s = spoken_bits(text)
    if not s:
        return []
    verb = re.compile(r"(?i)(?:^|\s+(?:and\s+)?then\s+|\s+and\s+|(?<=[,;])\s*)(" + _VERB + r")\b")
    hits = list(verb.finditer(s))
    if not hits:
        return [s]
    parts = []
    for i, hit in enumerate(hits):
        start = hit.start(1)
        end = hits[i + 1].start(1) if i + 1 < len(hits) else len(s)
        chunk = re.sub(r"[,;]\s*$", "", s[start:end]).strip()
        chunk = re.sub(r"\s+(?:and\s+)?then$", "", chunk, flags=re.I).strip()
        chunk = re.sub(r"\s+and$", "", chunk, flags=re.I).strip()
        if chunk:
            parts.append(chunk)
    return parts or [s]


def clean_app(name):
    name = re.sub(r"\s+(browser|app|application|window)$", "", name or "", flags=re.I)
    name = re.split(r"\b(?:for me|please)\b", name, 1, flags=re.I)[0]
    name = re.sub(r"\s+and$", "", name.strip(), flags=re.I)
    return name.strip().rstrip(".!,")


def folder_path(name):
    key = re.sub(r"[^a-z]", "", (name or "").casefold())
    folder = _FOLDERS.get(key)
    if not folder:
        return ""
    path = Path.home() / folder
    return str(path) if path.is_dir() else ""


def math_keys(text):
    s = " " + (text or "") + " "
    s = re.sub(r"(?i)\s+times\s+", "*", s)
    s = re.sub(r"(?i)\s+plus\s+", "+", s)
    s = re.sub(r"(?i)\s+minus\s+", "-", s)
    s = re.sub(r"(?i)\s+divided by\s+", "/", s)
    s = re.sub(r"(?i)\s+equals\s+", "=", s)
    s = re.sub(r"[^0-9+\-*/=.\s]", "", s)
    return re.sub(r"\s+", "", s)


def youtubeish(text):
    return bool(re.search(r"youtube|video|watch|\bplay\b", text or "", re.I))


def search_query(raw):
    q = (raw or "").strip().rstrip(".!")
    q = re.split(r"\b(?:for me|please)\b", q, 1, flags=re.I)[0].strip()
    q = re.sub(r"\s+on\s+(?:youtube|google|the web)$", "", q, flags=re.I)
    q = re.sub(r"\s+(?:youtube|google)$", "", q, flags=re.I)
    q = re.sub(r"^(?:for\s+)", "", q, flags=re.I)
    return q.strip()


def parse_type(clause):
    c = clause.strip()
    m = re.match(
        r"(?i)(?:start\s+)?(?:typing|writing|type|write)\s+"
        r"(?:in|into|on|inside)\s+(?:the\s+|my\s+)?(?P<app>.+?)\s*[:\-]\s*(?P<body>.+)$",
        c)
    if m:
        return clean_app(m.group("app")), m.group("body").strip()
    m = re.match(
        r"(?i)(?:start\s+)?(?:typing|writing|type|write)\s+"
        r"(?:in|into|on|inside)\s+(?:the\s+|my\s+)?"
        r"(?P<app>notepad|wordpad|calculator|chrome|brave|settings)\s+(?P<body>.+)$",
        c)
    if m:
        return m.group("app"), m.group("body").strip()
    m = re.match(r"(?i)(?:start\s+)?(?:type|write)\s*:\s*(?P<body>.+)$", c)
    if m:
        return "", m.group("body").strip()
    m = re.match(r"(?i)(?:start\s+)?(?:typing|writing|type|write)\s+(?P<body>.+)$", c)
    if m:
        body = m.group("body").strip()
        placed = re.match(r"(?i)(?:in|into|on|inside)\s+(?:the\s+|my\s+)?(.+)$", body)
        if placed and not re.search(r"[:\-]", body):
            return "", ""
        return "", body
    return None


def parse_clause(clause):
    c = spoken_bits(clause).strip().rstrip(",.;")
    if not c:
        return None
    low = c.casefold()
    if re.fullmatch(r"(?i)(?:stop listening|mute(?: the microphone)?|mute the mic|stop everything)", c):
        return ("stop",)
    if re.fullmatch(r"(?i)leave(?: the)? .+", c):
        return ("noop",)
    if re.fullmatch(r"(?i)(?:a )?blank line|(?:a )?new line|(?:a )?new paragraph", c):
        return ("keys", "enter")
    if re.fullmatch(r"(?i)select all", c):
        return ("keys", "ctrl+a")
    if re.fullmatch(r"(?i)copy(?: it| that| the result)?", c):
        return ("keys", "ctrl+c")
    if re.match(r"(?i)paste(?: it| that)?", c):
        return ("keys", "ctrl+v")
    if re.match(r"(?i)save(?: it)?(?: as .+)?$", c):
        return ("save", c)
    if re.search(r"(?i)new tab", c):
        return ("keys", "ctrl+t")
    if re.search(r"(?i)scroll down", c):
        return ("scroll", -8)
    if re.search(r"(?i)scroll up", c):
        return ("scroll", 8)
    if re.search(r"(?i)press enter|hit enter|press return", c):
        return ("keys", "enter")
    if re.search(r"(?i)press equals|hit equals", c):
        return ("keys", "equals")
    if re.fullmatch(r"(?i)(?:start|play)(?: the)? video", c) or re.search(r"(?i)click the first", c):
        return ("click_first",)
    if re.fullmatch(r"(?i)stop(?: the)? video", c):
        return ("keys", "space")
    if re.match(r"(?i)(?:switch to|focus|go back to)\s+", c):
        name = clean_app(re.sub(r"(?i)^(?:switch to|focus|go back to)\s+(?:the\s+|my\s+)?", "", c))
        return ("focus", name) if name else None
    if re.match(r"(?i)close\s+", c):
        name = clean_app(re.sub(r"(?i)^close\s+(?:the\s+|my\s+)?", "", c))
        return ("close", name) if name else None
    if re.match(r"(?i)go to\s+", c):
        name = clean_app(re.sub(r"(?i)^go to\s+(?:the\s+|my\s+)?", "", c))
        if folder_path(name):
            return ("open_path", folder_path(name))
        if re.search(r"(?i)windows settings|settings", name):
            return ("open_path", "ms-settings:")
        return ("open_name", name)
    typed = parse_type(c)
    if typed is not None:
        app, body = typed
        if not body:
            return None
        return ("type", app, body)
    if re.match(r"(?i)(?:open|launch|start)\s+", c) and not re.search(
            r"(?i)\b(typ|writ|search|click|play|scroll|press|dictat)\b", c):
        name = clean_app(re.sub(r"(?i)^(?:open|launch|start)\s+(?:the\s+|my\s+)?", "", c))
        if folder_path(name):
            return ("open_path", folder_path(name))
        if re.search(r"(?i)^windows settings$|^settings$", name):
            return ("open_path", "ms-settings:")
        return ("open_name", name) if name else None
    found = re.match(r"(?i)(?:search(?:\s+for)?|find|look up|play)\s+(.+)$", c)
    if found:
        query = search_query(found.group(1))
        if not query:
            return None
        kind = "youtube" if youtubeish(c) else "google"
        return ("search", kind, query)
    if "click" in low:
        return ("click_first",)
    return None


def script_plan(text):
    parts = clauses(text)
    if not parts:
        return None
    steps = []
    for part in parts:
        step = parse_clause(part)
        if not step:
            return None
        steps.append(step)
    return steps


def user32():
    return ctypes.windll.user32


def window_title(hwnd):
    buf = ctypes.create_unicode_buffer(512)
    user32().GetWindowTextW(hwnd, buf, 512)
    return buf.value


def iter_windows():
    user = user32()
    found = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(hwnd, lparam):
        if user.IsWindowVisible(hwnd):
            title = window_title(hwnd)
            if title:
                found.append((hwnd, title))
        return True

    user.EnumWindows(WNDENUMPROC(cb), 0)
    return found


_REUSE = {
    "notepad", "calculator", "calc", "wordpad", "paint", "mspaint",
    "explorer", "fileexplorer", "settings", "windowssettings",
}

_EXE_HINT = {
    "notepad": ("notepad.exe",),
    "calculator": ("calculator.exe", "calculatorapp.exe", "calc.exe"),
    "calc": ("calculator.exe", "calculatorapp.exe", "calc.exe"),
    "wordpad": ("wordpad.exe", "write.exe"),
    "paint": ("mspaint.exe", "paintdotnet.exe"),
    "mspaint": ("mspaint.exe",),
    "explorer": ("explorer.exe",),
    "fileexplorer": ("explorer.exe",),
}

def window_pid(hwnd):
    pid = wintypes.DWORD()
    user32().GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value

def exe_for_pid(pid):
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(32768)
        if kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel.CloseHandle(handle)

def find_window(name):
    key = re.sub(r"[^a-z0-9]", "", (name or "").casefold())
    if not key or len(key) < 3:
        return 0
    aliases = {
        "calc": "calculator",
        "mspaint": "paint",
        "fileexplorer": "explorer",
        "windowssettings": "settings",
    }
    key = aliases.get(key, key)
    hints = _EXE_HINT.get(key, ())
    best = None
    for hwnd, title in iter_windows():
        token = re.sub(r"[^a-z0-9]", "", title.casefold())
        image = Path(exe_for_pid(window_pid(hwnd))).name.casefold()
        by_exe = bool(hints) and image in hints
        if key == "notepad":
            hit = by_exe or token.endswith("notepad") or token == "notepad"
        elif key == "calculator":
            hit = by_exe or token.endswith("calculator") or token == "calculator"
        elif key == "explorer":
            hit = by_exe or "fileexplorer" in token
        else:
            hit = by_exe or key in token
        if hit and (best is None or len(title) < len(best[1])):
            best = (hwnd, title)
    return best[0] if best else 0


def find_browser():
    for hwnd, title in iter_windows():
        if _UNSAFE.search(title or ""):
            continue
        if re.search(r"(?i)brave|chrome|firefox|youtube|google chrome", title or ""):
            return hwnd
    return 0


def open_url(url, hooks):
    hwnd = find_browser()
    if hwnd:
        focus_hwnd(hwnd)
        time.sleep(0.2)
        send_hotkey("ctrl+l")
        time.sleep(0.12)
        hooks["send_unicode"](url)
        send_hotkey("enter")
        return url
    hooks["open_target"](url)
    return url


def open_or_focus(name, hooks):
    hwnd = find_window(name)
    if hwnd:
        focus_hwnd(hwnd)
        return "focus:" + (window_title(hwnd) or name)
    return resolve_open(name, hooks)


def focus_hwnd(hwnd):
    if not hwnd:
        return False
    user = user32()
    user.ShowWindow(hwnd, 9)
    user.SetForegroundWindow(hwnd)
    time.sleep(0.35)
    return user.GetForegroundWindow() == hwnd or True


def foreground_title():
    return window_title(user32().GetForegroundWindow())


def foreground_safe():
    return not _UNSAFE.search(foreground_title() or "")


def send_hotkey(spec):
    user = user32()

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("_", wintypes.DWORD),
                    ("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                    ("dwExtraInfo", ctypes.c_void_p), ("pad", ctypes.c_byte * 12)]

    if ctypes.sizeof(INPUT) != 40:
        return
    parts = spec.lower().split("+")
    vks = []
    for part in parts:
        if part in _VK:
            vks.append(_VK[part])
        elif len(part) == 1:
            vks.append(ord(part.upper()))
    if not vks:
        return
    mods, key = vks[:-1], vks[-1]
    seq = []
    for vk in mods:
        seq.append(INPUT(1, 0, vk, 0, 0, 0, None))
    seq.append(INPUT(1, 0, key, 0, 0, 0, None))
    seq.append(INPUT(1, 0, key, 0, 2, 0, None))
    for vk in reversed(mods):
        seq.append(INPUT(1, 0, vk, 0, 2, 0, None))
    for item in seq:
        user.SendInput(1, ctypes.byref(item), 40)
        time.sleep(0.02)


def click_xy(r, x, y, hooks):
    hooks["point_cursor"](r, x, y)
    time.sleep(0.08)
    user = user32()
    user.SetCursorPos(int(x), int(y))
    user.mouse_event(2, 0, 0, 0, 0)
    time.sleep(0.03)
    user.mouse_event(4, 0, 0, 0, 0)


def click_first(r, hooks):
    if not foreground_safe():
        hwnd = find_browser()
        if hwnd:
            focus_hwnd(hwnd)
        else:
            return
    user = user32()
    hwnd = user.GetForegroundWindow()
    if _UNSAFE.search(window_title(hwnd) or ""):
        return
    rect = RECT()
    user.GetWindowRect(hwnd, ctypes.byref(rect))
    w = max(1, rect.right - rect.left)
    h = max(1, rect.bottom - rect.top)
    x = rect.left + int(w * 0.30)
    y = rect.top + int(h * 0.34)
    click_xy(r, x, y, hooks)


def wheel(amount):
    user = user32()
    delta = int(amount) * 120
    user.mouse_event(0x0800, 0, 0, delta & 0xFFFFFFFF, 0)
    time.sleep(0.15)


def known_exe(name):
    key = re.sub(r"[^a-z0-9]", "", (name or "").casefold())
    root = Path(os.environ.get("SystemRoot") or r"C:\Windows")
    pf = Path(os.environ.get("ProgramFiles") or r"C:\Program Files")
    mapping = {
        "notepad": [root / "System32" / "notepad.exe"],
        "calculator": [root / "System32" / "calc.exe"],
        "calc": [root / "System32" / "calc.exe"],
        "wordpad": [root / "System32" / "write.exe",
                    pf / "Windows NT" / "Accessories" / "wordpad.exe"],
        "paint": [root / "System32" / "mspaint.exe"],
        "mspaint": [root / "System32" / "mspaint.exe"],
        "explorer": [root / "explorer.exe"],
        "fileexplorer": [root / "explorer.exe"],
    }
    for path in mapping.get(key, []):
        if path.is_file():
            return str(path)
    return ""


def resolve_open(name, hooks):
    folder = folder_path(name)
    if folder:
        hooks["open_target"](folder)
        return folder
    if re.search(r"(?i)^windows settings$|^settings$", name or ""):
        hooks["open_target"]("ms-settings:")
        return "ms-settings:"
    path = known_exe(name)
    if path:
        hooks["open_target"](path)
        return path
    hit = ""
    try:
        hit = hooks["resolve"](name) or ""
    except Exception:
        hit = ""
    if hit:
        if re.match(r"https?://", str(hit), re.I):
            return open_url(hit, hooks)
        hooks["open_target"](hit)
        return hit
    try:
        os.startfile(name)
        return name
    except OSError:
        pass
    url = hooks["site_url"](name)
    if url:
        return open_url(url, hooks)
    return ""


def ensure_app(name, hooks):
    if name:
        hwnd = find_window(name)
        if hwnd:
            focus_hwnd(hwnd)
            return True
        if not resolve_open(name, hooks):
            return False
        time.sleep(0.7)
        hwnd = find_window(name)
        if hwnd:
            focus_hwnd(hwnd)
        return True
    if not foreground_safe():
        return ensure_app("notepad", hooks)
    return True


def type_text(app, body, hooks):
    if app and app.casefold() == "calculator":
        keys = math_keys(body)
        body = keys or body
    if not ensure_app(app, hooks):
        raise OSError("app")
    if not foreground_safe():
        if not ensure_app("notepad", hooks):
            raise OSError("unsafe")
    hooks["send_unicode"](body[:800])


def save_as(clause, hooks):
    named = re.search(r"(?i)save(?: it)?(?: on the desktop| to the desktop)? as ([\\w .-]+)", clause)
    send_hotkey("ctrl+s")
    time.sleep(0.4)
    if named:
        name = named.group(1).strip().rstrip(".!")
        if not re.search(r"[\\/]", name):
            dest = str(Path.home() / "Desktop" / name)
            hooks["send_unicode"](dest)
            time.sleep(0.2)
            send_hotkey("enter")


def run_script(r, steps, hooks):
    acted = 0
    outcome = "Done"
    try:
        for step in steps:
            if r.get("cancel"):
                outcome = "Stopped"
                break
            kind = step[0]
            if kind == "noop":
                continue
            if kind == "stop":
                hooks["stop_all"]()
                outcome = "Stopped"
                acted += 1
                break
            if kind == "open_path":
                r["step"] = "Opening"
                hooks["open_target"](step[1])
                time.sleep(0.45)
                acted += 1
            elif kind == "open_name":
                r["step"] = "Opening"
                opened = open_or_focus(step[1], hooks)
                if not opened:
                    outcome = "Application or folder unavailable"
                    break
                if not str(opened).startswith("focus:"):
                    time.sleep(0.55)
                    hwnd = find_window(step[1])
                    if hwnd:
                        focus_hwnd(hwnd)
                acted += 1
            elif kind == "search":
                r["step"] = "Opening"
                kind_s, query = step[1], step[2]
                if kind_s == "youtube":
                    url = "https://www.youtube.com/results?search_query=" + quote_plus(query)
                else:
                    url = "https://www.google.com/search?q=" + quote_plus(query)
                open_url(url, hooks)
                time.sleep(0.8)
                acted += 1
            elif kind == "type":
                r["step"] = "Typing"
                type_text(step[1], step[2], hooks)
                acted += 1
            elif kind == "keys":
                r["step"] = "Typing"
                send_hotkey(step[1])
                acted += 1
            elif kind == "scroll":
                r["step"] = "Moving pointer"
                wheel(step[1])
                acted += 1
            elif kind == "click_first":
                r["step"] = "Moving pointer"
                click_first(r, hooks)
                acted += 1
            elif kind == "focus":
                r["step"] = "Opening"
                if not ensure_app(step[1], hooks):
                    outcome = "Application or folder unavailable"
                    break
                acted += 1
            elif kind == "close":
                r["step"] = "Opening"
                if ensure_app(step[1], hooks):
                    send_hotkey("alt+f4")
                    acted += 1
            elif kind == "save":
                r["step"] = "Typing"
                save_as(step[1], hooks)
                acted += 1
            else:
                outcome = "No action completed"
                break
            time.sleep(0.12)
        if acted and outcome == "No action completed":
            outcome = "Done"
        if acted and outcome == "Done" and any(s[0] in ("open_name", "open_path", "search") for s in steps) and not any(
                s[0] in ("type", "keys", "click_first") for s in steps):
            outcome = "Opened"
        if acted and outcome == "Done" and any(s[0] == "type" for s in steps) and not any(
                s[0] == "click_first" for s in steps):
            outcome = "Typed"
    except Exception:
        outcome = "Could not complete that"
    hooks["finish_now"](r, outcome)
