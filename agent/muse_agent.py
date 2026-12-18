"""Freefall Muse-planner agent. Runs on the Windows laptop, stdlib only.

Brain points its planner at this process:
  provider = "openai-compatible:muse", decider = "local"
  [base_urls] openai-compatible = "http://127.0.0.1:8795/v1"

Brain -> POST /v1/chat/completions (screenshot + task). This agent queues
the request; Muse (via relay_agent.py over the relay) polls GET /muse/next, looks at the
frame, and POSTs command lines to /muse/reply. Those lines stream back to
the brain as the planner's reply and go through Freefall's safety gate.

Muse can also start tasks: POST /muse/task {text, mode, private}.
Acting modes need FREEFALL_ALLOWED_MODES to include them (default
observe,dry-run,drive) and the first task asks in this terminal.
Audit log: freefall-audit.jsonl next to this file.
"""
import hashlib, webbrowser
from pathlib import Path
import importlib.util, json, os, queue, re, subprocess, sys, threading, time, uuid
from urllib.parse import urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OWNER = os.environ.pop("FREEFALL_OWNER_SECRET", None)
PORT = int(os.environ.get("MUSE_AGENT_PORT", "8795"))
ALLOWED = set(os.environ.get("FREEFALL_ALLOWED_MODES",
                             "observe,dry-run,drive,background").split(","))
BIN = os.environ.get("FREEFALL_WINDOWS_BIN", "freefall-windows")
FAKE_CMD = os.environ.get("MUSE_AGENT_FAKE_CMD", "")
AUDIT = os.path.join(os.path.expanduser("~"), ".freefall",
                     "freefall-audit.jsonl")
# Sign in with Muse: relay_agent writes relay-status.json; shell reads
# it through here and posts Connect/Revoke as relay-command.json.
RELAY_STATUS_FILE = os.environ.get(
    "FREEFALL_STATUS_FILE",
    os.path.join(os.path.expanduser("~"), ".freefall", "relay-status.json"))
RELAY_COMMAND_FILE = os.environ.get(
    "FREEFALL_COMMAND_FILE",
    os.path.join(os.path.expanduser("~"), ".freefall", "relay-command.json"))


CONSOLE_HTML = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Freefall</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root {
  --bg: #fbfaf8; --card: #fff; --sunken: #f1efeb; --text: #1c1a17; --muted: #8a857c;
  --orange: #f0734a; --orange-dark: #e86a3c; --amber: #e8a13c;
  --border: #e7e2d9; --grey-btn: #ece9e3;
}
* { box-sizing: border-box; }
body {
  margin: 0; padding: 16px; background: var(--bg); color: var(--text);
  font: 14px/1.45 -apple-system, "Segoe UI", system-ui, sans-serif;
}
header { display: flex; align-items: center; gap: 8px; }
.drop { width: 26px; height: 26px; }
h1 { font-size: 17px; margin: 0; flex: 1; }
h2 { font-size: 15px; margin: 0 0 6px; }
.conn { display: flex; align-items: center; gap: 6px; color: var(--muted); font-size: 13px; }
.dot { width: 8px; height: 8px; border-radius: 50%; }
.dot.amber { background: var(--amber); }
.dot.green { background: #3fae6a; }
.dot.red { background: #d9534f; }
.note, .card {
  background: var(--card); border: 1px solid var(--border);
  border-radius: 14px; padding: 12px 14px; margin: 14px 0;
}
.note.warn { border-color: var(--amber); background: #fdf6e9; }
.card.sunken { background: var(--sunken); border: none; }
.card.pairing { border-color: var(--orange); }
.muted { color: var(--muted); }
.mono { font-family: ui-monospace, Consolas, monospace; font-size: 12px; }
.ask {
  display: flex; align-items: center; gap: 10px; margin-top: 16px;
  background: var(--card); border: 1px solid var(--border);
  border-radius: 14px; padding: 8px 12px;
}
.mic {
  width: 34px; height: 34px; border: 2px solid var(--orange);
  border-radius: 50%; display: grid; place-items: center; flex: none;
}
.ask input { flex: 1; border: none; outline: none; font-size: 15px; background: none; min-width: 0; }
kbd {
  background: var(--sunken); border: 1px solid var(--border);
  border-radius: 6px; padding: 2px 7px; font-size: 12px; white-space: nowrap;
}
.subrow {
  display: flex; justify-content: space-between; gap: 8px;
  margin: 8px 2px 0; font-size: 13px; color: var(--muted);
}
.segments {
  display: flex; background: var(--sunken); border-radius: 12px;
  padding: 4px; margin-top: 16px;
}
.seg {
  flex: 1; border: none; background: none; padding: 7px 2px;
  border-radius: 9px; font-size: 14px; cursor: pointer; color: var(--muted);
}
.seg.selected {
  background: var(--card); color: var(--text); font-weight: 600;
  box-shadow: 0 1px 4px rgba(0,0,0,.12);
}
.seg:disabled { opacity: .45; cursor: not-allowed; }
.row { display: flex; gap: 10px; margin-top: 12px; align-items: center; }
.row.between { justify-content: space-between; margin-top: 0; }
.btn {
  border: none; border-radius: 999px; padding: 9px 18px;
  font-size: 14px; font-weight: 600; cursor: pointer;
  display: inline-flex; align-items: center; gap: 7px;
}
.btn.orange { background: linear-gradient(#f58a5f, var(--orange-dark)); color: #fff; }
.btn.grey { background: var(--grey-btn); color: var(--text); }
.btn.grow { flex: 1; justify-content: center; }
.btn:disabled { opacity: .5; cursor: not-allowed; }
.stop-sq { width: 9px; height: 9px; background: #d9534f; border-radius: 2px; }
.section-title { color: var(--muted); font-size: 13px; margin-top: 20px; }
.log {
  margin: 8px 0 0; max-height: 180px; overflow: auto; white-space: pre-wrap;
  font: 12px/1.5 ui-monospace, Consolas, monospace; color: #55504a;
}
#planner-frame { width: 100%; border-radius: 10px; border: 1px solid var(--border); }
#planner-system { white-space: pre-wrap; font-size: 12px; color: var(--muted); }
label { display: block; margin-top: 12px; font-weight: 600; }
textarea {
  width: 100%; margin-top: 6px; border: 1px solid var(--border);
  border-radius: 10px; padding: 10px; font: 13px ui-monospace, Consolas, monospace;
}
footer {
  display: flex; justify-content: space-between; gap: 8px;
  margin-top: 18px; padding-top: 12px; border-top: 1px solid var(--border);
  font-size: 12px;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #17161a; --card: #211f26; --sunken: #1c1a20; --text: #f2f0ec;
    --muted: #9b968e; --border: #322f38; --grey-btn: #2c2a33;
  }
  .note.warn { background: #2a2317; }
  .log { color: #c9c4ba; }
  textarea { background: var(--card); color: var(--text); }
}

body{max-width:520px;margin:0 auto}.ask input{color:var(--text)}
</style>
</head>
<body>
<header>
  <svg class="drop" viewBox="0 0 48 48" aria-hidden="true">
    <path d="M6 4 C14 20 20 26 30 30 a13 13 0 1 1 -18 -18 C10 10 7 6 6 4 Z"
          fill="#f0734a" stroke="#fff" stroke-width="2.5"/>
    <ellipse cx="27" cy="29" rx="4.5" ry="6" fill="#fff" opacity=".45"
             transform="rotate(-30 27 29)"/>
  </svg>
  <h1>Freefall</h1>
  <span id="conn" class="conn"><span id="conn-dot" class="dot amber"></span><span id="conn-text">Waiting for you</span></span>
</header>

<div id="offline" class="note warn" hidden>
  Freefall's agent isn't reachable. Open the Freefall app on this
  computer; it starts the agent itself. Nothing to configure here.
</div>

<section id="pairing" class="card pairing" hidden>
  <h2>Muse wants to connect</h2>
  <p id="pairing-detail" class="muted"></p>
  <p class="muted">Approving lets Muse send tasks within the scopes
  below. You can stop everything anytime with Esc twice in the app.</p>
  <div class="row">
    <button id="pairing-deny" class="btn grey">Deny</button>
    <button id="pairing-approve" class="btn orange">Approve</button>
  </div>
</section>

<div class="ask">
  <span class="mic" aria-hidden="true">
    <svg viewBox="0 0 24 24" width="18" height="18" fill="none"
         stroke="#e86a3c" stroke-width="2" stroke-linecap="round">
      <rect x="9" y="3" width="6" height="11" rx="3"/>
      <path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>
    </svg>
  </span>
  <input id="task" type="text" placeholder="Ask Freefall to do something"
         autocomplete="off">
  <kbd>^Space</kbd>
</div>
<div class="subrow"><span>Hold <kbd>^Space</kbd> to talk from any app</span>
<span class="muted">Instant: "scroll down"</span></div>

<div class="segments" role="tablist" aria-label="Mode">
  <button data-mode="dry-run" class="seg selected">Dry-run</button>
  <button data-mode="background" class="seg">Background</button>
  <button data-mode="drive" class="seg">Drive</button>
</div>
<p id="mode-note" class="muted">Plans and shows every step. Nothing is clicked.</p>
<div class="row">
  <button id="send" class="btn orange grow">Send task</button>
  <button id="stop" class="btn grey"><span class="stop-sq"></span>Stop</button>
</div>
<p id="task-msg" class="muted" role="status"></p>

<section id="planner" class="card" hidden>
  <h2>Planner request <span id="planner-id" class="muted mono"></span></h2>
  <p id="planner-text"></p>
  <img id="planner-frame" alt="Screen frame from Freefall" hidden>
  <details>
    <summary class="muted">System prompt</summary>
    <pre id="planner-system"></pre>
  </details>
  <label for="reply">Command lines</label>
  <textarea id="reply" rows="5" spellcheck="false"
    placeholder="click @12&#10;type &quot;hello&quot;&#10;done &quot;typed hello&quot;"></textarea>
  <div class="row">
    <button id="reply-send" class="btn orange grow">Send reply</button>
  </div>
  <p class="muted">Lines go through Freefall's safety gate before
  anything acts.</p>
</section>

<section>
  <h2 class="section-title">Now</h2>
  <div class="card sunken">
    <div class="row between">
      <strong id="now-title">Idle</strong>
      <span id="now-state" class="muted mono"></span>
    </div>
    <pre id="log" class="log"></pre>
  </div>
</section>

<footer>
  <span id="scopes" class="muted"></span>
  <span class="muted">Localhost only</span>
</footer>

<script>
// Freefall console. Talks only to this same-origin local agent.
// This page is the bridge surface Muse drives in Chrome: status, pairing
// approval, task box, planner inbox (frame + command-lines reply), stop.
const AGENT = ""; // same-origin only
const $ = (id) => document.getElementById(id);

const MODE_NOTES = {
  "dry-run": "Plans and shows every step. Nothing is clicked.",
  background: "Acts in your apps while you keep working. Your pointer stays put.",
  drive: "Moves your real pointer and keyboard. You watch it work.",
};
let mode = "dry-run";
let plannerId = null;
let lastTaskText = "";

async function api(path, options, timeoutMs = 8000) {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(AGENT + path, {
      headers: { "Content-Type": "application/json" },
      ...options,
      signal: ctrl.signal,
    });
    return { status: res.status, body: await res.json().catch(() => ({})) };
  } finally {
    clearTimeout(t);
  }
}

function setConn(state, text) {
  $("conn-dot").className = "dot " + state;
  $("conn-text").textContent = text;
}

function renderPairing(pairing) {
  const pending = pairing && pairing.pending;
  $("pairing").hidden = !pending;
  if (!pending) return;
  const scopes = (pending.requested_scopes || []).join(", ");
  const what = pending.text
    ? `Task: "${pending.text}" (${pending.mode || "dry-run"})`
    : pending.label || "Remote session";
  $("pairing-detail").textContent =
    what + (scopes ? ` · scopes: ${scopes}` : "") +
    (pending.fingerprint ? ` · fingerprint ${pending.fingerprint}` : "");
}

async function refresh() {
  try {
    const [{ body: status }, { body: pairing }] = await Promise.all([
      api("/muse/status"),
      api("/muse/pairing-pending"),
    ]);
    $("offline").hidden = true;
    const running = !!status.task_running;
    setConn(running ? "amber" : "green",
            running ? "Working" : pairing.approved ? "Ready" : "Waiting for you");
    $("scopes").textContent =
      "Scopes: " + (status.allowed || []).join(", ");
    document.querySelectorAll(".seg").forEach((b) => {
      b.disabled = !(status.allowed || []).includes(b.dataset.mode) &&
                   b.dataset.mode !== "dry-run";
    });
    $("now-title").textContent =
      lastTaskText || (running ? "Task running" : "Idle");
    $("now-state").textContent = running ? "running" : "";
    $("log").textContent = (status.log || []).join("\n");
    renderPairing(pairing);
  } catch {
    $("offline").hidden = false;
    setConn("red", "App not running");
    $("pairing").hidden = true;
  }
}

// Planner inbox long-poll. One in flight; re-arms after each reply/none.
// The agent holds /muse/next up to 25s, so this is cheap.
let nextInFlight = false;
async function pollNext() {
  if (nextInFlight || plannerId) return;
  nextInFlight = true;
  try {
    const { body } = await api("/muse/next", undefined, 30000);
    if (body && body.type === "planner_request") showPlanner(body);
  } catch {
    // Offline; refresh() shows it. Back off via the interval below.
    await new Promise((r) => setTimeout(r, 3000));
  } finally {
    nextInFlight = false;
  }
}

function showPlanner(req) {
  plannerId = req.id;
  $("planner").hidden = false;
  $("planner-id").textContent = "#" + req.id;
  $("planner-text").textContent = req.text || "";
  $("planner-system").textContent = req.system || "";
  const img = $("planner-frame");
  if (req.image) {
    img.src = req.image;
    img.hidden = false;
  } else {
    img.hidden = true;
    img.removeAttribute("src");
  }
  $("reply").value = "";
  $("reply").focus();
}

document.querySelectorAll(".seg").forEach((b) => {
  b.addEventListener("click", () => {
    mode = b.dataset.mode;
    document.querySelectorAll(".seg").forEach((x) =>
      x.classList.toggle("selected", x === b));
    $("mode-note").textContent = MODE_NOTES[mode];
  });
});

async function sendTask() {
  const text = $("task").value.trim();
  if (!text) return;
  lastTaskText = text;
  $("send").disabled = true;
  try {
    const { status, body } = await api("/muse/task", {
      method: "POST",
      body: JSON.stringify({ text, mode }),
    });
    if (status === 202) {
      $("task-msg").textContent =
        "Waiting for approval. Approve the pairing request above, then send again.";
    } else if (body.ok) {
      $("task-msg").textContent = `Sent (${mode}). Watch Now below.`;
      $("task").value = "";
    } else {
      $("task-msg").textContent =
        "Not sent: " + (body.error || status) +
        (body.allowed ? ` · allowed: ${body.allowed.join(", ")}` : "");
    }
  } catch {
    $("task-msg").textContent = "Agent unreachable. Is Freefall open?";
  } finally {
    $("send").disabled = false;
    refresh();
  }
}
$("send").addEventListener("click", sendTask);
$("task").addEventListener("keydown", (e) => {
  if (e.key === "Enter") sendTask();
});

$("stop").addEventListener("click", async () => {
  try {
    await api("/muse/stop", { method: "POST", body: "{}" });
    $("task-msg").textContent = "Stopped.";
  } catch {
    $("task-msg").textContent = "Agent unreachable.";
  }
  refresh();
});

async function decide(approve) {
  try {
    await api("/muse/pairing-decision", {
      method: "POST",
      body: JSON.stringify({ approve }),
    });
    $("task-msg").textContent = approve
      ? "Approved. Send the task again to run it."
      : "Denied.";
  } catch {
    $("task-msg").textContent = "Agent unreachable.";
  }
  refresh();
}
$("pairing-approve").addEventListener("click", () => decide(true));
$("pairing-deny").addEventListener("click", () => decide(false));

$("reply-send").addEventListener("click", async () => {
  const lines = $("reply").value.trim();
  if (!plannerId || !lines) return;
  try {
    const { body } = await api("/muse/reply", {
      method: "POST",
      body: JSON.stringify({ id: plannerId, lines }),
    });
    if (body.ok) {
      plannerId = null;
      $("planner").hidden = true;
      $("task-msg").textContent = "Reply sent through the safety gate.";
    } else {
      $("task-msg").textContent = "Reply rejected: " + (body.error || "?");
    }
  } catch {
    $("task-msg").textContent = "Agent unreachable.";
  }
  refresh();
});

refresh();
pollNext();
setInterval(refresh, 3000);
setInterval(pollNext, 5000);

</script>
</body>
</html>
'''.encode()


# ------------------------------------------------- subscription login
# /muse/login/* drives providers/login.py (ChatGPT dynamic agent-client
# registration, Claude Code OAuth paste-code). login.py + providers.py
# ship next to this file in the installer (agent/ resources); in the
# repo they live in ../providers. Credential JSON goes to Windows
# Credential Manager via providers.store_key under <provider>-login,
# never to disk/logs/page. On non-Windows (tests) store falls back to
# an in-memory dict so the flow is still exercisable.
def _load_sibling(name, *relpaths):
    here = os.path.dirname(os.path.abspath(__file__))
    for rel in relpaths:
        path = os.path.normpath(os.path.join(here, rel))
        if os.path.exists(path):
            spec = importlib.util.spec_from_file_location(
                f"freefall_{name}", path)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = mod  # dataclasses need this
            spec.loader.exec_module(mod)
            return mod
    return None


_login_mod = _load_sibling("login", "login.py", "../shell/src-tauri/agent/login.py", "../providers/login.py",
                           "../../providers/login.py")
_providers_mod = _load_sibling(
    "providers", "providers.py", "../shell/src-tauri/agent/providers.py", "../providers/providers.py",
    "../../providers/providers.py")
_login_state = {"chatgpt": None, "claude": None}   # in-flight logins
_cred_mem = {}  # non-Windows fallback only


def _cred_store(provider, cred):
    if _providers_mod is not None and sys.platform == "win32":
        # Windows generic credential blobs are limited to 2560 bytes.
        raw = cred.to_json()
        parts = [raw[i:i+1100] for i in range(0, len(raw), 1100)]
        name = provider + "-login"
        old = _providers_mod.load_key(name) or ""
        slot = "b" if old.startswith("chunks:a:") else "a"
        for i, part in enumerate(parts):
            _providers_mod.store_key(f"{provider}-{slot}-{i}-login", part)
        _providers_mod.store_key(name, f"chunks:{slot}:{len(parts)}")
        if old.startswith("chunks:"):
            _, previous, count = old.split(":")
            for i in range(int(count)):
                _providers_mod.delete_key(f"{provider}-{previous}-{i}-login")
    else:
        _cred_mem[provider] = cred.to_json()


def _cred_load(provider):
    raw = None
    if _providers_mod is not None and sys.platform == "win32":
        raw = _providers_mod.load_key(f"{provider}-login")
        if raw and raw.startswith("chunks:"):
            _, slot, count = raw.split(":")
            raw = "".join(_providers_mod.load_key(f"{provider}-{slot}-{i}-login") or ""
                          for i in range(int(count)))
    else:
        raw = _cred_mem.get(provider)
    if not raw or _login_mod is None:
        return None
    try:
        return _login_mod.Credential.from_json(raw)
    except Exception:
        return None


def refresh_credential(provider):
    """Refresh helper: load stored credential, refresh if stale,
    store back, return it (or None if never signed in)."""
    cred = _cred_load(provider)
    if cred is None or cred.fresh:
        return cred
    fn = {"chatgpt": _login_mod.chatgpt_refresh,
          "claude": _login_mod.claude_refresh}[provider]
    cred = fn(cred)
    _cred_store(provider, cred)
    return cred


def _login_done(provider, cred):
    _cred_store(provider, cred)
    audit("login_done", provider=provider, email=cred.email,
          model=cred.model)
    return {"ok": True, "provider": provider, "email": cred.email,
            "model": cred.model, "expires_at": cred.expires_at}

requests = queue.Queue()      # planner requests waiting for Muse
replies = {}                  # id -> queue of reply text
state = {"proc": None, "approved": False, "last_log": [], "pending": None, "decided": False}
runs = {}  # run_id -> per-task state, tasks run in parallel
lock = threading.Lock()

from live_local import Live, launch, shortcut
try:
    import permissions as _perm
except Exception:
    _perm=None
LIVE = Live(Path(BIN).parent)
PROFILE = Path.home() / ".freefall" / "planner.json"
MODEL_LOCK = threading.RLock()
DEFAULT = {"provider":"muse", "model":"muse", "baseUrl":""}
HOSTED = {"openai", "anthropic", "gemini", "deepseek", "openrouter"}


def profile():
    if not PROFILE.exists():
        return DEFAULT.copy()
    return json.loads(PROFILE.read_text(encoding="utf8"))


def save_profile(data):
    PROFILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = PROFILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf8")
    tmp.replace(PROFILE)
    return data


def model_action(m):
    action = m.get("action")
    if action == "current":
        return profile()
    provider = m["provider"]
    if provider in ("muse", "demo"):
        return save_profile(dict(DEFAULT, provider=provider, model="muse" if provider=="muse" else "fake"))
    if provider not in HOSTED | {"chatgpt", "local", "custom", "claude"}:
        raise ValueError("Choose a supported service.")
    base = ""
    vendor = provider
    key = m.get("key","").strip()
    if provider in ("local", "custom"):
        vendor = "openai-compatible"
        base = _providers_mod.check_base_url(vendor, m["baseUrl"].strip().rstrip("/"))
        if provider == "local" and urlsplit(base).hostname not in ("localhost","127.0.0.1","::1"):
            raise ValueError("Use a server on this computer.")
    target = provider if not base else hashlib.sha256(base.encode()).hexdigest()+"-login"
    if provider in ("chatgpt", "claude"):
        cred = refresh_credential(provider)
        if not cred:
            raise ValueError("Sign in first.")
        if provider == "chatgpt":
            data = _login_mod._get_json(_login_mod.CHATGPT_MODELS_URL, {"Authorization":"Bearer "+cred.access_token})
            choices = [{"id":x["slug"], "name":x.get("display_name") or x["slug"]}
                       for x in data.get("models",[]) if x.get("visibility")=="list" and x.get("slug")]
        else:
            choices = [{"id":cred.model, "name":cred.model}]
    else:
        key = key or _providers_mod.load_key(target)
        if provider in HOSTED and not key:
            raise ValueError("Enter your API key to connect.")
        choices = _providers_mod.fetch_models(vendor, base or None, key)
        if provider == "openai":
            choices = [x for x in choices if re.match(r"^(gpt-[456]|o[34])", x["id"])
                       and not re.search("audio|realtime|transcribe|tts|search|image|codex|deep-research", x["id"])]
            choices.sort(key=lambda x: x["id"] != "gpt-4.1-mini")
    if not choices:
        raise ValueError("No screen models found. Check your account or server.")
    model = m.get("model") or choices[0]["id"]
    if model not in {x["id"] for x in choices}:
        raise ValueError("That model is unavailable. Choose another.")
    if action == "list":
        return {"choices": choices}
    if action != "save":
        raise ValueError("Unknown action.")
    if key and provider not in ("chatgpt","claude"):
        _providers_mod.store_key(target,key)
    return save_profile({"provider":provider, "model":model, "baseUrl":base})


def planner_env(selected):
    provider, model = selected["provider"], selected["model"]
    if provider == "demo":
        return {"FREEFALL_PROVIDER":"fake", "FREEFALL_DECIDER":"local"}
    vendor = {"chatgpt":"openai","claude":"anthropic","local":"openai-compatible",
              "custom":"openai-compatible","muse":"openai-compatible"}.get(provider,provider)
    service = _providers_mod.get_provider(vendor)
    base = selected["baseUrl"] or service.default_base_url
    if provider == "muse":
        base = f"http://127.0.0.1:{PORT}/v1"
        key = ""
    elif provider in ("chatgpt","claude"):
        cred = refresh_credential(provider)
        if not cred:
            raise ValueError("Sign in again.")
        key = cred.access_token
    else:
        target = provider if not selected["baseUrl"] else hashlib.sha256(base.encode()).hexdigest()+"-login"
        key = _providers_mod.load_key(target) or ""
        if provider in HOSTED and not key:
            raise ValueError("Reconnect your model in Settings.")
    env = {"FREEFALL_PROVIDER":vendor+":"+model, "FREEFALL_DECIDER":"local",
           "FREEFALL_"+vendor.upper().replace("-","_")+"_BASE_URL":base}
    if service.key_envs:
        env[service.key_envs[0]] = key
    return env


def audit(event, **kw):
    os.makedirs(os.path.dirname(AUDIT), exist_ok=True)
    with open(AUDIT, "a") as f:
        f.write(json.dumps({"ts": time.time(), "event": event, **kw}) + "\n")

def extract(payload):
    """Last user text + first image data-url from a chat completions call."""
    text, image = "", ""
    for m in payload.get("messages", []):
        c = m.get("content")
        if isinstance(c, str) and m.get("role") == "user":
            text = c
        elif isinstance(c, list):
            for part in c:
                if part.get("type") == "text":
                    text = part.get("text", text)
                if part.get("type") == "image_url":
                    image = part["image_url"]["url"]
    system = next((m["content"] for m in payload.get("messages", [])
                   if m.get("role") == "system"
                   and isinstance(m.get("content"), str)), "")
    return system, text, image

def stop_all():
    LIVE.stop()
    with lock:
        state.update(approved=False, pending=None, decided=True, decision_id=None)
        if state["proc"] and state["proc"].poll() is None:
            state["proc"].terminate()
        for q in list(replies.values()):
            q.put('done "Stopped"')
        while not requests.empty():
            try:
                requests.get_nowait()
            except queue.Empty:
                break


def emergency_watch():
    import ctypes
    previous = False
    last = 0
    while True:
        down = bool(ctypes.windll.user32.GetAsyncKeyState(27) & 0x8000)
        if down and not previous:
            now = time.monotonic()
            if now - last < 1.0:
                stop_all()
                with open(RELAY_COMMAND_FILE, "w") as f:
                    json.dump({"action": "revoke", "id": uuid.uuid4().hex}, f)
                last = 0
            else:
                last = now
        previous = down
        time.sleep(.015)


_drive_grant_until = 0
def owner_prompt(question, seconds):
    # Routine actions (open/launch apps, remembered approvals) never nag.
    if _perm and _perm.classify(question) == "allow":
        audit("auto_allow", question=question)
        return True
    rid = uuid.uuid4().hex
    with lock:
        if state["pending"]:
            return False
        state.update(pending={"id": rid, "question": question, "seconds": seconds},
                     decided=False, decision_id=None)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        with lock:
            if not state["pending"]:
                ok = state.get("decision_id") == rid and state.get("answer") is True
                if ok and _perm: _perm.remember(question)
                return ok
        time.sleep(.08)
    with lock:
        if (state["pending"] or {}).get("id") == rid:
            state["pending"] = None
    return False


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    @property
    def route(self):
        return urlsplit(self.path).path

    def host_ok(self):
        # DNS-rebinding guard: this loopback agent only answers requests
        # addressed to loopback names, never a public hostname that
        # happens to resolve here.
        host = (self.headers.get("Host") or "").strip().lower()
        if host.startswith("["):
            name = host[1:].split("]", 1)[0]
        else:
            name = host.rsplit(":", 1)[0] if ":" in host else host
        return name in ("127.0.0.1", "localhost", "::1")

    def reject_host(self):
        self.send_json({"error": "bad_host"}, 403)
        return True

    def body(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n) or b"{}")

    def trusted_origin(self):
        # CORS only for our own surfaces: Tauri shell, local dev,
        # Freefall browser extension. Public web origins get nothing,
        # so a random site still cannot read this loopback agent.
        origin = (self.headers.get("Origin") or "").strip()
        if origin in ("tauri://localhost", "http://tauri.localhost",
                      "https://tauri.localhost"):
            return origin
        if re.fullmatch(r"http://(localhost|127\.0\.0\.1)(:\d+)?", origin):
            return origin
        if re.fullmatch(r"(chrome|moz)-extension://[A-Za-z0-9-]+", origin):
            return origin
        return None

    def send_cors(self):
        origin = self.trusted_origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods",
                             "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Vary", "Origin")

    def do_OPTIONS(self):
        origin = self.headers.get("Origin")
        if origin and origin not in ("http://tauri.localhost", "https://tauri.localhost", "tauri://localhost"):
            return self.send_json({"error": "app_only"}, 403)
        if not self.host_ok():
            return self.reject_host()
        self.send_response(204)
        self.send_cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def send_json(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers(); self.wfile.write(data)

    def send_console(self):
        self.send_response(200)
        self.send_cors()
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; "
                         "script-src 'unsafe-inline'; img-src data: blob:; "
                         "connect-src 'self'; base-uri 'none'; "
                         "form-action 'none'; frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(CONSOLE_HTML)))
        self.end_headers(); self.wfile.write(CONSOLE_HTML)

    def do_GET(self):
        origin = self.headers.get("Origin")
        if origin and origin not in ("http://tauri.localhost", "https://tauri.localhost", "tauri://localhost"):
            return self.send_json({"error": "app_only"}, 403)
        if not self.host_ok():
            return self.reject_host()
        if self.route in ("/", "/console"):
            self.send_console()
        elif self.route == "/muse/next":
            try:
                req = requests.get(timeout=1)
                self.send_json(req if req["id"] in replies else {"type": "none"})
            except queue.Empty:
                self.send_json({"type": "none"})
        elif self.route == "/muse/pairing-pending":
            self.send_json({"pending": state["pending"], "decision_id": state.get("decision_id"),
                            "approved": state["approved"],
                            "decided": state["decided"],
                            "allowed": sorted(ALLOWED)})
        elif self.route == "/muse/relay-status":
            try:
                status = json.load(open(RELAY_STATUS_FILE))
            except Exception:
                status = {"connected": False, "sign_in_state": "offline",
                          "login_code": None, "connected_to_muse": None,
                          "error": "relay agent has not written status "
                                   "(not running or crashed on start)"}
            # Surface sidecar log tail so the shell shows the real
            # crash (missing script/websockets) instead of "offline".
            try:
                log = os.path.join(os.path.expanduser("~"), ".freefall",
                                   "logs", "relay.log")
                tail = open(log, errors="replace").read()[-2000:]
                status["log_tail"] = tail.strip().splitlines()[-8:]
                if not status.get("connected") and not status.get("error") \
                        and tail.strip():
                    status["error"] = tail.strip().splitlines()[-1]
            except Exception:
                status.setdefault("log_tail", [])
            self.send_json(status)
        elif self.route == "/muse/voice-next":
            import time as _t
            end=_t.time()+25
            item=None
            while _t.time()<end and not (item:=LIVE.voice_next()):
                _t.sleep(.2)
            self.send_json(item or {"type":"none"})
        elif self.route == "/muse/status":
            from urllib.parse import urlparse, parse_qs
            rid = parse_qs(urlparse(self.path).query).get("run_id",[None])[0]
            run = runs.get(rid) if rid else None
            src = run or state
            self.send_json({"ok": True, "allowed": sorted(ALLOWED),
                            "task_running": src.get("running",False),
                            "run_id":src.get("run_id"), "exit_code":src.get("exit_code"),
                            "executed":src.get("executed",0),"previewed":src.get("previewed",0),
                            "log": src.get("last_log",[])[-30:]})
        else:
            self.send_json({"error": "not_found"}, 404)

    def do_POST(self):
        origin = self.headers.get("Origin")
        if origin and origin not in ("http://tauri.localhost", "https://tauri.localhost", "tauri://localhost"):
            return self.send_json({"error": "app_only"}, 403)
        if not self.host_ok():
            return self.reject_host()
        if self.route == "/v1/chat/completions":
            return self.planner()
        if self.route == "/muse/reply":
            m = self.body()
            q = replies.get(m.get("id"))
            if not q:
                return self.send_json({"error": "unknown_id"}, 404)
            q.put(m.get("lines", ""))
            audit("planner_reply", id=m.get("id"), lines=m.get("lines"))
            return self.send_json({"ok": True})
        if self.route == "/muse/pairing-request":
            # Relay agent surfaces a console pairing request for the
            # shell approval pill (no terminal, no inbound ports).
            m = self.body()
            with lock:
                if state["pending"] or not m.get("id"):
                    return self.send_json({"error": "busy"}, 409)
                state.update(pending=m, approved=False, decided=False, decision_id=None)
            return self.send_json({"ok": True})
        if self.route == "/muse/pairing-decision":
            m = self.body()
            if OWNER and m.get("owner") != OWNER:
                return self.send_json({"error": "owner_only"}, 403)
            with lock:
                pending = state["pending"]
                if not pending or not m.get("id") or pending.get("id") != m["id"]:
                    return self.send_json({"error": "stale_request"}, 409)
                answer = m.get("approve") is True
                if not pending.get("question"):
                    state["approved"] = answer
                state.update(pending=None, decided=True, answer=answer, decision_id=m["id"])
            return self.send_json({"ok": True, "approved": answer})
        if self.route == "/muse/model":
            m = self.body()
            if not OWNER or m.get("owner") != OWNER:
                return self.send_json({"error":"owner_only"},403)
            action = m.get("action")
            if action in ("start","voice_test","voice_diag","listen","mute","end","call_start"):
                LIVE.note("model action: "+str(action))
            if action == "voice_diag":
                return self.send_json(LIVE.diagnostics())
            if action == "voice_test":
                try:
                    return self.send_json(LIVE.voice_test())
                except Exception as e:
                    return self.send_json({**LIVE.diagnostics(),
                                           "error": str(e)}, 400)
            if action in ("listen", "mute"):
                return self.send_json(LIVE.poll(m))
            if action == "end":
                stop_all()
                return self.send_json({"ok":True})
            if action in ("start","call_start"):
                try:
                    selected = profile()
                    if selected["provider"] == "demo":
                        return self.send_json({"error":"Choose a connected assistant first."},400)
                    mode="call" if action=="call_start" else m.get("mode")
                    return self.send_json(LIVE.start(selected,m.get("private"),planner_env(selected),mode=mode))
                except Exception as e:
                    return self.send_json({"error":"Could not start voice: "
                        +str(e),"voice_diag":LIVE.diagnostics()},400)
            if action == "local":
                # Only the native owner bridge may request local shortcuts or live control.
                selected = profile()
                if m.get("session") and not LIVE.valid(m,selected):
                    return self.send_json({"error":"Session changed. Start Live again."},409)
                if state.get("running") or state["pending"]:
                    return self.send_json({"error":"Stop the current task first."},409)
                item = shortcut(m.get("text","")) if not m.get("private") else None
                if item and selected["provider"] != "demo":
                    try:
                        return self.send_json(launch(item))
                    except OSError:
                        return self.send_json({"error":"Windows could not open "+item[2]},400)
                if selected["provider"] == "muse":
                    try:
                        if not json.loads(Path(RELAY_STATUS_FILE).read_text()).get("session"):
                            raise ValueError()
                    except (OSError,ValueError):
                        return self.send_json({"error":"Connect Muse in Models first."},409)
                m["mode"] = "dry-run" if selected["provider"]=="demo" else "drive"
                return self.task(m)
            if action == "task":
                return self.task(m)
            try:
                with MODEL_LOCK:
                    result = model_action(m)
                return self.send_json(result)
            except (ValueError, _providers_mod.ProviderError, _login_mod.LoginError) as exc:
                return self.send_json({"error":str(exc)},400)
            except Exception:
                return self.send_json({"error":"Could not connect. Check your account and network."},400)
        if self.route.startswith("/muse/login/"):
            return self.login_route(self.body())
        if self.route == "/muse/voice-reply":
            m = self.body()
            return self.send_json(LIVE.voice_reply(str(m.get("text",""))[:1000]))
        if self.route == "/muse/task":
            return self.task(self.body())
        if self.route == "/muse/relay-command":
            m = self.body()
            if m.get("action") not in ("new_code", "revoke"):
                return self.send_json({"error": "bad_action"}, 400)
            stop_all()
            os.makedirs(os.path.dirname(RELAY_COMMAND_FILE) or ".",
                        exist_ok=True)
            with open(RELAY_COMMAND_FILE, "w") as f:
                json.dump({"id": uuid.uuid4().hex,
                           "action": m["action"]}, f)
            audit("relay_command", action=m["action"])
            return self.send_json({"ok": True, "action": m["action"]})
        if self.route == "/muse/stop":
            stop_all()
            audit("stop")
            return self.send_json({"ok": True})
        self.send_json({"error": "not_found"}, 404)


    def login_route(self, m):
        if _login_mod is None:
            return self.send_json(
                {"error": "login module not bundled with agent"}, 500)
        try:
            if self.route == "/muse/login/chatgpt/start":
                saved = _cred_load("chatgpt")
                host = PROFILE.with_name("chatgpt-host")
                host.parent.mkdir(parents=True, exist_ok=True)
                if not host.exists():
                    host.write_text(saved.host_id if saved else str(uuid.uuid4()))
                saved = saved or _login_mod.Credential("chatgpt","",host_id=host.read_text())
                login = _login_mod.ChatGPTLogin.start(saved, agent_name="Nimbus")
                try:
                    if os.name == "nt":
                        os.startfile(login.auth_url)
                    elif not webbrowser.open(login.auth_url):
                        raise OSError("Browser unavailable")
                except OSError as exc:
                    login._server.server_close()
                    raise ValueError("Could not launch your default browser. Check your Windows browser settings.") from exc
                _login_state["chatgpt"] = login
                audit("login_start", provider="chatgpt")
                return self.send_json({"ok": True,
                                       "auth_url": login.auth_url})
            if self.route == "/muse/login/chatgpt/wait":
                login = _login_state.get("chatgpt")
                if login is None:
                    return self.send_json(
                        {"error": "no ChatGPT login in progress"}, 409)
                _login_state["chatgpt"] = None
                # Blocks until loopback callback (shell fetch waits).
                cred = login.wait(timeout=300)
                return self.send_json(_login_done("chatgpt", cred))
            if self.route == "/muse/login/claude/start":
                login = _login_mod.ClaudeLogin.start()
                _login_state["claude"] = login
                audit("login_start", provider="claude")
                return self.send_json({"ok": True,
                                       "auth_url": login.auth_url})
            if self.route == "/muse/login/claude/complete":
                login = _login_state.get("claude")
                if login is None:
                    return self.send_json(
                        {"error": "no Claude login in progress"}, 409)
                _login_state["claude"] = None
                cred = login.complete(m.get("code", ""))
                return self.send_json(_login_done("claude", cred))
            if self.route == "/muse/login/refresh":
                provider = m.get("provider", "")
                if provider not in ("chatgpt", "claude"):
                    return self.send_json({"error": "bad_provider"}, 400)
                cred = refresh_credential(provider)
                if cred is None:
                    return self.send_json(
                        {"error": "not_signed_in", "provider": provider},
                        404)
                return self.send_json(
                    {"ok": True, "provider": provider,
                     "email": cred.email, "model": cred.model,
                     "expires_at": cred.expires_at})
            if self.route == "/muse/login/status":
                out = {}
                for provider in ("chatgpt", "claude"):
                    cred = _cred_load(provider)
                    out[provider] = bool(cred) and {
                        "email": cred.email, "model": cred.model,
                        "expires_at": cred.expires_at,
                        "fresh": cred.fresh}
                return self.send_json({"ok": True, "login": out})
        except Exception as e:
            # LoginError messages never contain token material.
            audit("login_failed", route=self.route, error=str(e)[:200])
            return self.send_json({"error": str(e)}, 400)
        return self.send_json({"error": "not_found"}, 404)

    def planner(self):
        system, text, image = extract(self.body())
        rid = uuid.uuid4().hex[:12]
        q = queue.Queue(); replies[rid] = q
        requests.put({"type": "planner_request", "id": rid,
                      "system": system, "text": text, "image": image})
        audit("planner_request", id=rid, text=text[:200])
        print(f"[agent] planner request {rid}: {text[:120]}", flush=True)
        try:
            lines = q.get(timeout=600)
        except queue.Empty:
            lines = 'done "planner timed out waiting for Muse"'
        finally:
            replies.pop(rid, None)
        # Stream as OpenAI-style SSE, one chunk per line.
        self.send_response(200)
        self.send_cors()
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for line in lines.splitlines():
            chunk = {"choices": [{"delta": {"content": line + "\n"},
                                  "finish_reason": None}]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.flush()
        end = {"choices": [{"delta": {}, "finish_reason": "stop"}],
               "usage": {"prompt_tokens": 0, "completion_tokens": 0}}
        self.wfile.write(f"data: {json.dumps(end)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n"); self.wfile.flush()

    def task(self, m):
        mode = m.get("mode", "dry-run")
        try:
            with MODEL_LOCK:
                selected = profile()
                if selected["provider"] == "demo" and mode != "dry-run":
                    return self.send_json({"error":"Demo only supports dry runs."},403)
                if m.get("remote") and selected["provider"] != "muse":
                    return self.send_json({"error":"Choose Muse on this PC first."},403)
                extra = planner_env(selected) if not FAKE_CMD else {}
        except Exception:
            return self.send_json({"error":"Reconnect your account in Models."},400)
        if mode not in ("dry-run", "drive", "background") or mode not in ALLOWED:
            audit("scope_denied", mode=mode, text=m.get("text"))
            return self.send_json({"error": "scope_denied", "mode": mode,
                                   "allowed": sorted(ALLOWED)}, 403)
        if not isinstance(m.get("text"), str) or not m["text"].strip() or len(m["text"]) > 8000:
            return self.send_json({"error": "invalid_task"}, 400)
        if m.get("private") is not None and not isinstance(m["private"], str):
            return self.send_json({"error": "invalid_target"}, 400)
        local_session = bool(OWNER and m.get("owner")==OWNER and not m.get("remote")
                             and LIVE.valid(m,selected))
        global _drive_grant_until
        if mode == "drive" and not local_session and time.monotonic() > _drive_grant_until:
            if not owner_prompt("Allow screen and input control for this task? " + m.get("text", ""), 30):
                return self.send_json({"error": "drive_denied"}, 403)
            if not m.get("remote"):
                _drive_grant_until = time.monotonic() + 1800
        with lock:
            if not state["approved"] and not FAKE_CMD and not (OWNER and m.get("owner") == OWNER):
                # No terminal prompt: the shell app shows an approval
                # pill; Muse retries the task after approval.
                if state["pending"]:
                    return self.send_json({"error":"busy"}, 409)
                state["pending"] = {"id": uuid.uuid4().hex, "mode": mode, "text": m.get("text"),
                                    "private": m.get("private"),
                                    "requested_scopes": sorted(ALLOWED)}
                state["decided"] = False
                audit("pairing_pending", mode=mode, text=m.get("text"))
                return self.send_json({"error": "pairing_pending",
                                       "pending": state["pending"]}, 202)
            if FAKE_CMD:
                cmd = FAKE_CMD.split()
            else:
                cmd = [BIN, "--mode", mode, "--text", m.get("text", "")]
                if m.get("private"):
                    cmd += ["--private", m["private"]]
                if mode == "drive":
                    cmd += ["--allow-drive"]
                if local_session:
                    warm = LIVE.warm()
                    if warm:
                        cmd += ["--brain",warm["FREEFALL_OWNER_BRAIN"]]
                        extra.update(warm)
                cmd += ["--yes"]  # consent already given at approval above
            if local_session and not LIVE.valid(m,selected):
                return self.send_json({"error":"Session ended."},409)
            run={"last_log":[],"exit_code":None,"executed":0,"previewed":0,"mode":mode,"run_id":uuid.uuid4().hex,"running":True,"proc":None}
            runs[run["run_id"]]=run
            state.update(last_log=run["last_log"],exit_code=None,executed=0,previewed=0,mode=mode,run_id=run["run_id"])
            nonce = uuid.uuid4().hex
            run["proc"] = state["proc"] = subprocess.Popen(
                stdin=subprocess.PIPE, env={**os.environ, **extra, "FREEFALL_PILL_NONCE": nonce,
                                            "FREEFALL_ALLOW_DRIVE": "0"},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                args=cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, errors="replace")
            state["running"] = True
            audit("task_start", mode=mode, text=m.get("text"),
                  private=m.get("private"))
            threading.Thread(target=self.pump, args=(run["proc"], nonce, run), daemon=True).start()
        self.send_json({"ok": True, "mode": mode, "run_id":state["run_id"]})

    def pump(self, proc, nonce, run=None):
        run = run or state
        for line in proc.stdout:
            if line.startswith(nonce+"result "):
                _,executed,previewed = line.split()
                run.update(executed=int(executed),previewed=int(previewed))
                state.update(executed=int(executed),previewed=int(previewed))
                continue
            if line.startswith(nonce):
                prompt = json.loads(line[len(nonce):])
                ok = owner_prompt(prompt["summary"], min(30, prompt["seconds"]))
                if proc.poll() is None:
                    proc.stdin.write("yes\n" if ok else "no\n")
                    proc.stdin.flush()
                continue
            run["last_log"].append(line.rstrip())
            print("[freefall]", line.rstrip(), flush=True)
        code=proc.wait()
        with lock:
            run.update(running=False,exit_code=code)
            if state["proc"] is proc:
                state.update(running=False,exit_code=code)
        audit("task_end", exit=code)

if __name__ == "__main__":
    print(f"Muse planner agent starting, allowed modes: "
          f"{sorted(ALLOWED)}", flush=True)

    if sys.platform == "win32" and not FAKE_CMD:
        threading.Thread(target=emergency_watch, daemon=True).start()
    class PlannerServer(ThreadingHTTPServer):
        allow_reuse_address = False
        def server_bind(self):
            import socket
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()

    server = PlannerServer(("127.0.0.1", PORT), H)
    PORT = server.server_port
    # Publish the actual bound socket only after listen() succeeds.
    ready = os.environ.pop("NIMBUS_READY_FILE", "")
    if ready:
        path = Path(ready)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(f"{os.getpid()} {PORT}", encoding="ascii")
        tmp.replace(path)
    print(f"Nimbus planner ready on loopback port {PORT}", flush=True)
    server.serve_forever()
