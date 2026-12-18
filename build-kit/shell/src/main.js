// Freefall Windows shell frontend — macOS Freefall popover, exactly:
// header + ask field + Live toggle + mode segments + Now + Recent.
// Live-first: the primary surface is an
// always-on realtime voice+screen session (talk, it acts mid-sentence,
// barge in to interrupt), like the macOS app. Task mode (typed /
// push-to-talk batch tasks) is the secondary tab. One UI for the Tauri
// popover and the browser remote console. Wired to muse_agent.py where endpoints exist:
//   GET  /muse/status  POST /muse/task  POST /muse/stop
//   GET  /muse/next    POST /muse/reply
// Zero manual setup: in the Tauri shell, first run auto-writes config,
// starts brain+agent sidecars and surfaces pairing as an in-app pill
// (see packaging/ZERO-SETUP.md). Browser console keeps graceful offline
// state. API keys are never persisted here.
const $ = (id) => document.getElementById(id);
const LS_SETTINGS = "freefall.settings.v1";
const LS_HISTORY = "freefall.history.v1";
const LS_ONBOARDED = "freefall.onboarded.v1";

const DEFAULTS = {
  mode: "dry-run", scope: "whole", privateApp: "",
  driveConsent: false, driveAllowed: false,
  provider: "muse", model: "", baseUrl: "http://127.0.0.1:11434/v1",
  decider: "local", ptt: "Ctrl+Space", spoken: false,
  liveProvider: "gemini-live", liveModel: "gemini-live-1", liveSpeak: true,
  stt: "local", sttLang: "", pointer: "normal",
  confirm: { send: true, delete: true, pay: true, credentials: true },
  excludeApps: "", appNotes: true, autostart: false, autoupdate: true,
  appearance: "light", showBuddy: true,
  agentUrl: new URLSearchParams(location.search).get("agent") ||
    "http://127.0.0.1:8795",
};
let settings = load(LS_SETTINGS, DEFAULTS);
let history = load(LS_HISTORY, []);
let agentOnline = false;
const tauriInvoke = window.__TAURI__?.core?.invoke || null;
async function shell(cmd, args = {}) {
  if (!tauriInvoke) return null;
  try { return await tauriInvoke(cmd, args); }
  catch (e) { logLine("shell " + cmd + " failed: " + e); return null; }
}
// First run / every launch self-heal: config + sidecars, no terminal.
async function autoSetup() {
  const r = await shell("setup_first_run", {
    provider: settings.provider === "muse" ? "openai-compatible" : settings.provider,
    model: settings.provider === "muse" ? "muse" : settings.model,
    baseUrl: settings.provider === "muse"
      ? "http://127.0.0.1:8795/v1" : settings.baseUrl });
  if (r) logLine("auto-setup: " + r);
  pairingPollLoop();
}
// Pairing approval pill: replaces terminal y/N forever.
let pairingPolling = false;
async function pairingPollLoop() {
  if (pairingPolling) return; pairingPolling = true;
  while (true) {
    try {
      const raw = tauriInvoke ? await shell("pairing_pending")
        : JSON.stringify(await api("/muse/pairing-pending", null, 3500));
      const data = raw ? JSON.parse(raw) : null;
      const req = data?.pending || (data?.id ? data : null);
      if (req && !data?.decided) await new Promise((resolve) => {
        const scopes = req.requested_scopes || req.scopes || [];
        showConfirm((req.source === "relay"
            ? `Muse wants to connect: scopes ${scopes.join(", ")}`
            : `Pairing request from ${req.label || "console"}: ` +
              `scopes ${scopes.join(", ")}`) +
          (req.fingerprint ? `, key ${req.fingerprint}` : ""),
          async (ok) => {
            // muse_agent HTTP is the decision channel relay_agent
            // polls; works in Tauri and browser alike.
            await api("/muse/pairing-decision",
              { approve: ok, scopes }, 3500).catch(() => {});
            resolve();
          });
      });
    } catch { /* agent offline or endpoint not landed yet */ }
    await new Promise((r) => setTimeout(r, 4000));
  }
}
let plannerId = null;
let pollingPlanner = false;

function load(key, fallback) {
  try {
    const raw = JSON.parse(localStorage.getItem(key) || "null");
    if (Array.isArray(fallback)) return Array.isArray(raw) ? raw : fallback;
    return { ...structuredClone(fallback), ...(raw || {}) };
  } catch { return structuredClone(fallback); }
}
function saveSettings() {
  localStorage.setItem(LS_SETTINGS, JSON.stringify(settings));
  const el = $("settings-saved");
  if (el) el.textContent = "saved " + new Date().toLocaleTimeString();
  renderEgress();
}
function saveHistory() {
  localStorage.setItem(LS_HISTORY, JSON.stringify(history.slice(0, 100)));
}
function toast(msg) {
  const t = $("toast"); t.textContent = msg; t.classList.remove("hidden");
  setTimeout(() => t.classList.add("hidden"), 3200);
}
function logLine(msg) {
  const el = $("task-log");
  el.textContent += `[${new Date().toLocaleTimeString()}] ${msg}\n`;
  el.scrollTop = el.scrollHeight;
}

// ---- agent API -------------------------------------------------------
async function api(path, data, timeoutMs = 8000) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const res = await fetch(settings.agentUrl.replace(/\/$/, "") + path, {
      method: data ? "POST" : "GET",
      headers: data ? { "Content-Type": "application/json" } : {},
      body: data ? JSON.stringify(data) : undefined,
      signal: ctl.signal,
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw Object.assign(new Error(body.error || res.status), { body });
    return body;
  } finally { clearTimeout(timer); }
}

function setStatus(text, dot) {
  $("agent-status").textContent = text;
  $("status-dot").className = "dot " + dot;
}
function sendingText() {
  const p = PROVIDERS[settings.provider];
  const who = settings.provider === "muse" ? "Muse"
    : settings.provider === "demo" || settings.provider === "local"
    ? "nothing leaves this PC"
    : (p?.label || settings.provider) +
      (settings.model ? " (" + settings.model + ")" : "");
  return (settings.scope === "private" ? "One app" : "Whole screen") +
    " · " + who;
}
async function refreshStatus() {
  try {
    const s = await api("/muse/status", null, 3500);
    agentOnline = true;
    setStatus(s.task_running ? "Working" : "Ready",
      s.task_running ? "orange" : "green");
    $("agent-status").title =
      `agent online · allowed: ${(s.allowed || []).join(", ")}`;
    $("sending-line").classList.remove("hidden");
    $("sending-text").textContent = sendingText();
    $("remote-status").textContent = "connected to agent";
    if (Array.isArray(s.log) && s.log.length)
      $("task-log").dataset.agentLog = s.log.join("\n");
  } catch {
    agentOnline = false;
    setStatus("Waiting for you", "amber");
    $("agent-status").title = "agent offline";
    $("sending-line").classList.add("hidden");
    $("remote-status").textContent = "not connected";
  }
  $("offline-banner").classList.toggle("hidden", agentOnline);
  return agentOnline;
}

// ---- companion -------------------------------------------------------
const COMPANION_STATES = ["idle", "listening", "thinking", "working",
  "paused", "error", "done"];
const COMPANION_GLYPH = { paused: "||", waiting: "||", error: "!", done: "\u2713" };
const COMPANION_DOT = { idle: "orange", listening: "orange", thinking: "orange",
  acting: "orange", speaking: "orange", working: "orange",
  paused: "amber", waiting: "amber", error: "red", done: "green" };
function setCompanion(state) {
  const mini = $("companion-mini");
  if (mini) mini.className = "drop " + state;
  const drop = $("companion-drop");
  if (drop) {
    drop.className = "drop big " + state;
    drop.innerHTML = COMPANION_GLYPH[state]
      ? `<span class="glyph">${COMPANION_GLYPH[state]}</span>` : "";
  }
  const wrap = $("companion");
  if (wrap) wrap.className = "companion " + state;
  $("companion-label").textContent =
    state === "error" ? "Can't do that" :
    state[0].toUpperCase() + state.slice(1);
  $("companion-dot").className = "dot " + (COMPANION_DOT[state] || "orange");
  if (state === "waiting" || state === "paused")
    setStatus("Waiting for you", "amber");
}
function buildCompanionStates() {
  const wrap = $("companion-states");
  for (const s of COMPANION_STATES) {
    const b = document.createElement("button");
    b.textContent = s; b.onclick = () => setCompanion(s);
    wrap.appendChild(b);
  }
}
function drawInk(kind) {
  const svg = $("overlay-ink");
  const W = svg.clientWidth || 600, H = svg.clientHeight || 230;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const ink = "#ff6233";
  if (kind === "clear") { svg.innerHTML = ""; return; }
  if (kind === "point")
    svg.innerHTML = `<circle cx="${W * .38}" cy="${H * .42}" r="7" fill="${ink}"/>
      <text x="${W * .38 + 14}" y="${H * .42 + 4}" fill="${ink}">Search</text>`;
  if (kind === "circle")
    svg.innerHTML = `<ellipse cx="${W * .38}" cy="${H * .42}" rx="62" ry="26"
      fill="none" stroke="${ink}" stroke-width="3"/>`;
  if (kind === "arrow")
    svg.innerHTML = `<line x1="${W * .75}" y1="${H * .8}" x2="${W * .42}" y2="${H * .46}"
      stroke="${ink}" stroke-width="3" marker-end="url(#ah)"/>
      <defs><marker id="ah" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto">
      <path d="M0,0 L7,3 L0,6" fill="${ink}"/></marker></defs>`;
  if (kind === "highlight")
    svg.innerHTML = `<rect x="${W * .24}" y="${H * .3}" width="${W * .3}" height="${H * .24}"
      fill="rgba(255,180,84,.22)" stroke="${ink}" stroke-width="2"/>`;
  setCompanion("working");
}

// ---- modes, scope, tasks --------------------------------------------
const MODE_HELP = {
  "dry-run": "Shows what it would do. Nothing is clicked.",
  background: "Acts in your apps while you keep working. Your pointer stays put.",
  drive: "Uses your real mouse and keyboard. Move to take over.",
  guide: "Explains, points and draws. You do the clicking; it never acts.",
};
function currentScope() {
  return document.querySelector('input[name="scope"]:checked')?.value || "whole";
}
function renderMode() {
  document.querySelectorAll("#mode-picker button").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === settings.mode);
    b.disabled = b.dataset.mode === "drive" && !settings.driveAllowed;
    b.title = b.disabled ? "Enable Drive in Settings > Safety first" : "";
  });
  $("mode-help").textContent = MODE_HELP[settings.mode];
  $("drive-consent-row").classList.toggle("hidden", settings.mode !== "drive");
  $("drive-consent").checked = !!settings.driveConsent;
  $("scope-badge").textContent = settings.mode +
    (currentScope() === "private" ? " · private" : "");
  $("private-row").classList.toggle("hidden", currentScope() !== "private");
}
// ---- Now card (mac now/stepRow) ---------------------------------------
let nowTimer = null, nowStarted = 0;
function renderSteps(steps) {
  const ol = $("now-steps"); ol.innerHTML = "";
  $("now-empty").classList.toggle("hidden", steps.length > 0);
  for (const st of steps) {
    const li = document.createElement("li");
    li.className = st.status;
    li.innerHTML = `<span class="glyph">${st.status === "done" ? "\u2713" :
      st.status === "failed" ? "\u2715" : ""}</span>
      <span class="step-text"></span><span class="step-time"></span>`;
    li.children[1].textContent = st.text;
    li.children[2].textContent = st.time || "";
    ol.appendChild(li);
  }
}
function nowStart(title) {
  $("now-title").textContent = title;
  nowStarted = Date.now();
  clearInterval(nowTimer);
  const tick = () => {
    const sec = Math.floor((Date.now() - nowStarted) / 1000);
    $("now-timer").textContent =
      Math.floor(sec / 60) + ":" + String(sec % 60).padStart(2, "0");
  };
  tick(); nowTimer = setInterval(tick, 500);
  renderSteps([{ status: "active", text: "Planning" },
               { status: "todo", text: "Acting" },
               { status: "todo", text: "Check the result" }]);
}
function nowFinish(ok, note) {
  clearInterval(nowTimer);
  renderSteps([
    { status: "done", text: "Planned" },
    { status: ok ? "done" : "failed", text: note || (ok ? "Done" : "Stopped") },
  ]);
  setStatus(ok ? "Ready" : "Waiting for you", ok ? "green" : "amber");
}
function addHistory(entry) {
  history.unshift({ ts: Date.now(), ...entry });
  saveHistory(); renderHistory();
}
function ago(ts) {
  const sec = (Date.now() - ts) / 1000;
  if (sec < 3600) return Math.max(1, Math.round(sec / 60)) + " m";
  if (sec < 86400) return Math.round(sec / 3600) + " h";
  return new Date(ts).toLocaleDateString(undefined, { weekday: "short" });
}
function renderHistory() {
  $("history-empty").classList.toggle("hidden", history.length > 0);
  const fill = (list, full) => {
    if (!list) return;
    list.innerHTML = "";
    for (const h of history.slice(0, full ? 100 : 4)) {
      const li = document.createElement("li");
      const done = !/offline|denied|failed/.test(h.status);
      li.innerHTML = `<span class="glyph" style="width:17px;height:17px;border-radius:50%;
        display:grid;place-items:center;font-size:9px;font-weight:800;
        color:var(--canopy);background:var(--canopy-soft)">${done ? "\u2713" : "\u2715"}</span>
        <span class="hist-title"></span><span class="hist-meta"></span>`;
      li.children[1].textContent = h.text;
      li.children[1].title = `${new Date(h.ts).toLocaleString()} · ${h.mode}` +
        (h.private ? ` · private ${h.private}` : "") + ` · ${h.status}`;
      li.children[2].textContent = ago(h.ts);
      if (full) {
        const rerun = document.createElement("button");
        rerun.textContent = "Run again"; rerun.className = "link-btn";
        rerun.onclick = () => { showView("popover"); sendTask(h.text, h.mode, h.private); };
        li.appendChild(rerun);
      }
      list.appendChild(li);
    }
  };
  fill($("history-list"), false);
  fill($("history-full"), true);
}
async function sendTask(text, mode, privateApp) {
  text = (text || "").trim();
  if (!text) { toast("Type a task first"); return; }
  if (mode === "drive" && !settings.driveConsent) {
    toast("Drive needs the consent toggle first"); setCompanion("paused");
    return;
  }
  if (mode === "background" && !privateApp) {
    toast("Background mode needs a private app name"); return;
  }
  setCompanion("thinking");
  nowStart(text);
  setStatus("Working", "orange");
  logLine(`task (${mode}${privateApp ? ", private " + privateApp : ""}): ${text}`);
  try {
    const r = await api("/muse/task",
      { text, mode, private: privateApp || undefined });
    agentOnline = true;
    logLine("agent accepted: " + JSON.stringify(r));
    addHistory({ text, mode, private: privateApp || "", status: "running" });
    setCompanion("working");
    pollTaskLog();
  } catch (e) {
    const why = e.body?.error || e.message;
    logLine("task not started: " + why);
    addHistory({ text, mode, private: privateApp || "",
      status: agentOnline ? "denied: " + why : "offline" });
    setCompanion("error");
    nowFinish(false, "Not started: " + why);
    refreshStatus();
  }
}
let logPoll = null;
function pollTaskLog() {
  clearInterval(logPoll);
  let seen = 0;
  logPoll = setInterval(async () => {
    try {
      const s = await api("/muse/status", null, 3500);
      const lines = s.log || [];
      for (; seen < lines.length; seen++) logLine(lines[seen]);
      if (!s.task_running) {
        clearInterval(logPoll);
        if (history[0]?.status === "running") {
          history[0].status = "finished"; saveHistory(); renderHistory();
        }
        setCompanion("done");
        nowFinish(true, "Done");
        logLine("task finished");
      }
    } catch { clearInterval(logPoll); refreshStatus(); }
  }, 1500);
}
async function stopAll() {
  if (live.on) liveEnd("global stop");
  setCompanion("paused");
  nowFinish(false, "Stopped");
  try { await api("/muse/stop", {}); logLine("stop sent"); toast("Stopped"); }
  catch { logLine("stop failed: agent offline. Esc twice on the laptop stops it."); }
}

// ---- remote console + planner inbox ----------------------------------
async function plannerPollLoop() {
  while (pollingPlanner) {
    try {
      const m = await api("/muse/next", null, 30000);
      if (m.type === "planner_request") showPlannerRequest(m);
    } catch {
      $("remote-status").textContent = "planner inbox: agent unreachable, retrying";
      await new Promise((r) => setTimeout(r, 3000));
    }
  }
}
function showPlannerRequest(m) {
  plannerId = m.id;
  $("planner-empty").classList.add("hidden");
  $("planner-live").classList.remove("hidden");
  $("planner-text").textContent = m.text || "(no text)";
  $("planner-system").textContent = m.system || "";
  if (m.image) {
    $("live-screen").src = m.image;
    $("screen-caption").textContent =
      "Frame from planner request " + m.id + ", " +
      new Date().toLocaleTimeString();
  }
  setCompanion("thinking");
  toast("Planner request waiting");
}
async function submitPlan() {
  if (!plannerId) { toast("No planner request waiting"); return; }
  const lines = $("planner-reply").value.trim();
  if (!lines) { toast("Write at least one command line"); return; }
  try {
    await api("/muse/reply", { id: plannerId, lines });
    logLine("plan sent for " + plannerId);
    plannerId = null;
    $("planner-live").classList.add("hidden");
    $("planner-empty").classList.remove("hidden");
    $("planner-reply").value = "";
    setCompanion("working");
  } catch (e) { toast("Reply failed: " + (e.body?.error || e.message)); }
}

// ---- provider-agnostic model fetching --------------------------------
// The key is read from the password field at click time, sent only to the
// selected provider, and never persisted. In the Tauri shell this fetch
// goes through the brain (no browser CORS limits); here some providers
// may refuse browser calls, which is reported plainly.
const PROVIDERS = {
  muse: { label: "Muse planner", key: false,
    note: "No key. Muse plans from the console/chat; frames go to Muse only." },
  demo: { label: "Demo", key: false,
    note: "Scripted offline model. Dry-run only, nothing leaves the laptop." },
  chatgpt: { label: "ChatGPT plan", key: false, login: "chatgpt",
    note: "Sign in with ChatGPT in your browser; uses your plan, no API key." },
  openai: { label: "OpenAI", key: true,
    url: () => "https://api.openai.com/v1/models",
    headers: (k) => ({ Authorization: "Bearer " + k }) },
  anthropic: { label: "Anthropic", key: true, login: "claude",
    url: () => "https://api.anthropic.com/v1/models?limit=100",
    headers: (k) => ({ "x-api-key": k, "anthropic-version": "2023-06-01",
      "anthropic-dangerous-direct-browser-access": "true" }) },
  gemini: { label: "Google Gemini", key: true,
    url: (k) => "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200&key=" +
      encodeURIComponent(k),
    headers: () => ({}) },
  deepseek: { label: "DeepSeek", key: true,
    url: () => "https://api.deepseek.com/models",
    headers: (k) => ({ Authorization: "Bearer " + k }) },
  openrouter: { label: "OpenRouter", key: true,
    url: () => "https://openrouter.ai/api/v1/models",
    headers: (k) => k ? { Authorization: "Bearer " + k } : {} },
  custom: { label: "Custom OpenAI-compatible", key: true, base: true,
    url: (k, base) => base.replace(/\/$/, "") + "/models",
    headers: (k) => k ? { Authorization: "Bearer " + k } : {} },
  local: { label: "Local", key: false, base: true,
    url: (k, base) => base.replace(/\/$/, "") + "/models",
    headers: () => ({}) },
};
let fetchedModels = [];
function modelBadges(m) {
  const id = (m.id || "").toLowerCase();
  const badges = [];
  const arch = m.architecture || {};
  const inputs = arch.input_modalities || arch.modality || "";
  if (String(inputs).includes("image") ||
      /vision|vl\b|-vl|llava|pixtral|gpt-4o|gpt-5|claude|gemini|qwen.*vl|internvl|moondream/.test(id))
    badges.push("vision");
  if (m.supported_parameters?.includes?.("tools") ||
      /gpt|claude|gemini|qwen|llama|deepseek|mistral/.test(id))
    badges.push("tools");
  const ctx = m.context_length || m.contextLength || m.inputTokenLimit;
  if (ctx) badges.push(Math.round(ctx / 1000) + "k ctx");
  return badges;
}
function renderModelList(filter = "") {
  const list = $("model-list"); if (!list) return;
  list.innerHTML = "";
  const shown = fetchedModels.filter((m) =>
    m.id.toLowerCase().includes(filter.toLowerCase())).slice(0, 80);
  for (const m of shown) {
    const li = document.createElement("li");
    const b = document.createElement("button");
    b.textContent = m.id; b.className = "ghost";
    b.onclick = () => { settings.model = m.id; $("set-model").value = m.id;
      saveSettings(); toast("Model: " + m.id); };
    li.appendChild(b);
    for (const badge of modelBadges(m)) {
      const s = document.createElement("span");
      s.className = "badge"; s.textContent = badge; li.appendChild(s);
    }
    if (settings.model === m.id) li.classList.add("selected");
    list.appendChild(li);
  }
  if (fetchedModels.length && !shown.length)
    list.innerHTML = "<li class='muted'>No models match that search.</li>";
}
async function fetchModels(provider, key, baseUrl, statusEl) {
  const p = PROVIDERS[provider];
  if (!p) throw new Error("unknown provider");
  if (!p.url) { statusEl.textContent = p.note; return []; }
  if (p.key && provider !== "openrouter" && provider !== "custom" && !key)
    throw new Error("paste an API key first (it is not saved here)");
  statusEl.textContent = "fetching from " + p.label + "...";
  const res = await fetch(p.url(key, baseUrl || settings.baseUrl),
    { headers: p.headers(key) });
  if (!res.ok) throw new Error(p.label + " returned " + res.status);
  const body = await res.json();
  const raw = body.data || body.models || [];
  fetchedModels = raw.map((m) => ({
    ...m, id: (m.id || m.name || "").replace(/^models\//, ""),
  })).filter((m) => m.id).sort((a, b) => a.id.localeCompare(b.id));
  statusEl.textContent = fetchedModels.length + " models from " + p.label;
  return fetchedModels;
}
function renderProviderUI() {
  const p = PROVIDERS[settings.provider] || PROVIDERS.muse;
  $("login-row").classList.toggle("hidden", !p.login);
  $("login-chatgpt").classList.toggle("hidden", p.login !== "chatgpt");
  $("login-claude").classList.toggle("hidden", p.login !== "claude");
  $("set-api-key").disabled = !p.key;
  $("set-api-key").placeholder = p.key
    ? "stored in Windows Credential Manager, never here"
    : "no key needed for " + p.label;
  $("fetch-models").disabled = !p.url;
  if (!p.url) $("fetch-status").textContent = p.note;
  renderEgress();
}
function renderEgress() {
  const p = PROVIDERS[settings.provider] || PROVIDERS.muse;
  const el = $("egress-note"); if (!el) return;
  el.textContent = settings.provider === "muse"
    ? "Screen frames and task text go to Muse as planner. No model key, no other hosted service."
    : settings.provider === "demo" || settings.provider === "local"
    ? "Nothing leaves this computer with the " + p.label + " planner."
    : "While a task runs, screen frames, your task text and the target app's text go to " +
      p.label + (settings.model ? " (" + settings.model + ")" : "") +
      ". Password values never leave. The safety check is " +
      (settings.decider === "local" ? "the offline local checker."
        : "a hosted decision model you named.");
}

// ---- settings ---------------------------------------------------------
function bindSettings() {
  const map = [
    ["set-provider", "provider"], ["set-model", "model"],
    ["set-base-url", "baseUrl"], ["set-decider", "decider"],
    ["set-stt", "stt"], ["set-stt-lang", "sttLang"],
    ["set-pointer", "pointer"], ["set-exclude", "excludeApps"],
    ["set-agent-url", "agentUrl"],
  ];
  for (const [id, key] of map) {
    const el = $(id); el.value = settings[key] ?? "";
    el.addEventListener("change", () => {
      settings[key] = el.value; saveSettings();
      if (key === "provider") { renderProviderUI(); fetchedModels = []; renderModelList(); }
      if (key === "agentUrl") { $("remote-agent-url").value = el.value; refreshStatus(); }
    });
  }
  const checks = [
    ["set-live-speak", "liveSpeak"], ["set-spoken", "spoken"], ["set-drive-allowed", "driveAllowed"],
    ["set-app-notes", "appNotes"], ["set-autostart", "autostart"],
    ["set-autoupdate", "autoupdate"],
  ];
  for (const [id, key] of checks) {
    const el = $(id); el.checked = !!settings[key];
    el.addEventListener("change", () => {
      settings[key] = el.checked; saveSettings(); renderMode();
    });
  }
  for (const k of ["send", "delete", "pay", "credentials"]) {
    const el = $("confirm-" + k);
    el.checked = settings.confirm[k] !== false;
    el.addEventListener("change", () => {
      settings.confirm[k] = el.checked; saveSettings();
    });
  }
  document.querySelectorAll('input[name="set-scope"]').forEach((r) => {
    r.checked = r.value === settings.scope;
    r.addEventListener("change", () => {
      settings.scope = r.value;
      document.querySelector(`input[name="scope"][value="${r.value}"]`).checked = true;
      saveSettings(); renderMode();
    });
  });
  $("set-ptt").value = settings.ptt;
  $("ptt-hint").textContent = "^" + settings.ptt.split("+").at(-1);
  $("ptt-keycap").textContent = "^" + settings.ptt.split("+").at(-1);
  $("record-ptt").onclick = () => {
    $("set-ptt").value = "press keys...";
    const onKey = (e) => {
      e.preventDefault();
      const parts = [];
      if (e.ctrlKey) parts.push("Ctrl");
      if (e.altKey) parts.push("Alt");
      if (e.shiftKey) parts.push("Shift");
      if (e.metaKey) parts.push("Win");
      if (!["Control", "Alt", "Shift", "Meta"].includes(e.key))
        parts.push(e.key === " " ? "Space" : e.key);
      if (parts.length && !["Ctrl", "Alt", "Shift", "Win"].includes(parts.at(-1))) {
        settings.ptt = parts.join("+");
        $("set-ptt").value = settings.ptt;
        $("ptt-hint").textContent = "^" + settings.ptt.split("+").at(-1);
        $("ptt-keycap").textContent = $("ptt-hint").textContent;
        saveSettings();
        removeEventListener("keydown", onKey, true);
      }
    };
    addEventListener("keydown", onKey, true);
  };
  $("fetch-models").onclick = async () => {
    try {
      await fetchModels(settings.provider, $("set-api-key").value.trim(),
        $("set-base-url").value.trim(), $("fetch-status"));
      renderModelList($("model-search").value);
    } catch (e) {
      $("fetch-status").textContent = "fetch failed: " + e.message +
        " (browser CORS can block this; the shell fetches via the brain)";
    }
  };
  $("model-search").addEventListener("input", (e) => renderModelList(e.target.value));
  // Subscription login via the local agent (providers/login.py behind
  // /muse/login/*): agent opens the browser flow, token lands in
  // Credential Manager, never in this page. Claude shows a code to paste.
  const loginCall = async (path, body) => {
    const res = await fetch(settings.agentUrl.replace(/\/$/, "") + path, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}) });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || ("login failed " + res.status));
    return data;
  };
  $("login-chatgpt").onclick = async () => {
    try {
      const d = await loginCall("/muse/login/chatgpt/start");
      window.open(d.auth_url, "_blank");
      $("login-note").textContent = "Finish sign-in in your browser, then come back.";
      const done = await loginCall("/muse/login/chatgpt/wait");
      $("login-note").textContent = "Signed in" + (done.email ? " as " + done.email : "") +
        (done.model ? " · " + done.model : "");
      if (done.model) { settings.model = done.model; $("set-model").value = done.model; saveSettings(); }
    } catch (e) { $("login-note").textContent = e.message; }
  };
  $("login-claude").onclick = async () => {
    try {
      const d = await loginCall("/muse/login/claude/start");
      window.open(d.auth_url, "_blank");
      $("login-code").classList.remove("hidden");
      $("login-code-submit").classList.remove("hidden");
      $("login-note").textContent = "Approve in your browser, copy the code it shows, paste it here.";
    } catch (e) { $("login-note").textContent = e.message; }
  };
  $("login-code-submit").onclick = async () => {
    try {
      const done = await loginCall("/muse/login/claude/complete",
        { code: $("login-code").value.trim() });
      $("login-code").value = "";
      $("login-note").textContent = "Signed in" + (done.email ? " as " + done.email : "");
    } catch (e) { $("login-note").textContent = e.message; }
  };
  $("rerun-onboarding").onclick = () => startOnboarding(true);
  $("preview-confirm").onclick = () =>
    showConfirm("Press Search in the target app?");
  renderProviderUI();
  const applyTheme = () => {
    const dark = settings.appearance === "dark" ||
      (settings.appearance === "system" &&
       matchMedia("(prefers-color-scheme: dark)").matches);
    document.documentElement.dataset.theme = dark ? "dark" : "light";
  };
  const appSel = $("set-appearance");
  appSel.value = settings.appearance || "light";
  appSel.onchange = () => { settings.appearance = appSel.value; saveSettings(); applyTheme(); };
  applyTheme();
  const buddy = $("set-buddy");
  buddy.checked = settings.showBuddy !== false;
  buddy.onchange = () => { settings.showBuddy = buddy.checked; saveSettings();
    $("companion").style.visibility = buddy.checked ? "" : "hidden"; };
  const risky = $("confirm-risky");
  const syncRisky = () => {
    risky.checked = ["send","delete","pay","credentials"]
      .some((k) => settings.confirm[k] !== false);
    $("confirm-detail").style.opacity = risky.checked ? "" : ".45";
  };
  risky.onchange = () => {
    for (const k of ["send","delete","pay","credentials"]) {
      settings.confirm[k] = risky.checked;
      $("confirm-" + k).checked = risky.checked;
    }
    saveSettings(); syncRisky();
  };
  syncRisky();
}

// ---- confirmation pill (UI wired; agent endpoint is stub) ------------
let confirmTimer = null;
function showConfirm(text, onAnswer) {
  const pill = $("confirm-pill");
  $("confirm-text").textContent = text;
  pill.classList.remove("hidden");
  setCompanion("paused");
  let left = 30;
  const ring = () => {
    $("confirm-count").textContent = left;
    $("confirm-in").textContent = "in " + left + " s";
    const arc = $("confirm-ring-arc");
    if (arc) arc.style.strokeDashoffset = String(97.4 * (1 - left / 30));
  };
  ring();
  clearInterval(confirmTimer);
  const finish = (ok) => {
    clearInterval(confirmTimer);
    pill.classList.add("hidden");
    logLine("confirmation " + (ok ? "approved" : "denied/timed out") + ": " + text);
    setCompanion(ok ? "working" : "idle");
    onAnswer?.(ok);
  };
  confirmTimer = setInterval(() => {
    left--; ring();
    if (left <= 0) finish(false); // no answer means no
  }, 1000);
  $("confirm-cancel").onclick = () => finish(false);
  $("confirm-now").onclick = () => finish(true);
}

// ---- doctor ------------------------------------------------------------
async function runDoctor() {
  const rows = [];
  const online = await refreshStatus();
  rows.push([online, "Laptop agent reachable at " + settings.agentUrl,
    online ? "" : "the shell starts it itself; check Settings > Doctor"]);
  let allowed = [];
  if (online) {
    try { allowed = (await api("/muse/status", null, 3500)).allowed || []; }
    catch { /* already reported */ }
  }
  rows.push([allowed.includes(settings.mode),
    `Mode "${settings.mode}" allowed by agent scope`,
    allowed.length ? "allowed: " + allowed.join(", ") : "unknown while offline"]);
  const p = PROVIDERS[settings.provider];
  rows.push([settings.provider === "muse" || settings.provider === "demo" ||
      settings.provider === "chatgpt" || !!settings.model,
    "Planner: " + p.label + (settings.model ? " · " + settings.model : ""),
    settings.model ? "" : "fetch and pick a model, or use Muse planner"]);
  rows.push([settings.mode !== "drive" || settings.driveConsent,
    "Drive consent", settings.mode === "drive" && !settings.driveConsent
      ? "turn on Allow Drive mode in Settings > Safety" : ""]);
  rows.push([settings.mode !== "background" || !!settings.privateApp,
    "Private app for Background mode", settings.privateApp || "not set"]);
  const mic = await navigator.permissions?.query({ name: "microphone" })
    .then((r) => r.state).catch(() => "unknown");
  rows.push([mic === "granted", "Microphone permission: " + mic,
    mic === "granted" ? "" : "needed for Live; shell uses WASAPI"]);
  rows.push([!!(window.SpeechRecognition || window.webkitSpeechRecognition),
    "Browser speech recognition (prototype PTT)",
    "shell uses local Whisper/Parakeet or cloud STT"]);
  let relay = null;
  if (online) {
    try { relay = await api("/muse/relay-status", null, 3500); }
    catch { /* reported below */ }
  }
  rows.push([!!relay?.connected,
    "Relay agent " + (relay?.connected ? "connected, code ready"
      : "offline"),
    relay?.error || (relay?.log_tail || []).join(" | ")
      || "check ~/.freefall/logs/relay.log"]);
  rows.push([true, "Settings storage: localStorage prototype",
    "shell: config file + Credential Manager for keys"]);
  const list = $("doctor-list"); list.innerHTML = "";
  let problems = 0;
  for (const [ok, label, hint] of rows) {
    if (!ok) problems++;
    const li = document.createElement("li");
    li.innerHTML = `<span class="${ok ? "status-ok" : "status-bad"}">
      ${ok ? "ok" : "fix"}</span> <span></span>
      <div class="hist-meta"></div>`;
    li.children[1].textContent = label;
    li.children[2].textContent = hint || "";
    list.appendChild(li);
  }
  $("doctor-summary").textContent = problems
    ? problems + " problem(s) to fix before a real task."
    : "Ready. Dry-run first, then act.";
  renderEgress();
}

// ---- push to talk (browser prototype) ----------------------------------
function bindPTT() {
  const btn = $("ptt");
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  let rec = null;
  const start = () => {
    setCompanion("listening"); btn.classList.add("recording");
    if (!SR) { toast("No browser speech here; shell captures mic via WASAPI"); return; }
    rec = new SR();
    rec.interimResults = true;
    if (settings.sttLang) rec.lang = settings.sttLang;
    rec.onresult = (e) => {
      $("ask").value = [...e.results].map((r) => r[0].transcript).join("");
    };
    rec.onend = () => { btn.classList.remove("recording"); setCompanion("idle"); };
    rec.start();
  };
  const stop = () => { rec?.stop(); btn.classList.remove("recording"); };
  btn.addEventListener("pointerdown", start);
  btn.addEventListener("pointerup", stop);
  btn.addEventListener("pointerleave", stop);
}


// ---- Live session (primary surface) -----------------------------------
// Brain protocol: client sends live.start {provider, speak} / live.stop,
// mic PCM16 24 kHz on channel 2, voice out PCM16 24 kHz on channel 3;
// brain emits live.state / live.transcript / live.activity. The shell
// bridge feeds those events to handleLiveEvent(); muse_agent.py has no
// live endpoint yet, so start/stop/interrupt below try the agent and
// report the stub plainly instead of faking a session.
const LIVE_PROVIDERS = {
  "gemini-live": { label: "Gemini Live", vendor: "gemini", key: true,
    defaultModel: "gemini-live-1",
    url: (k) => "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200&key=" + encodeURIComponent(k),
    headers: () => ({}), filter: (id) => /live|duplex/.test(id) },
  "openai-realtime": { label: "OpenAI Realtime", vendor: "openai", key: true,
    defaultModel: "gpt-realtime-2.1",
    url: () => "https://api.openai.com/v1/models",
    headers: (k) => ({ Authorization: "Bearer " + k }),
    filter: (id) => /realtime/.test(id) },
  qwen: { label: "Qwen Omni realtime", vendor: "qwen", key: true,
    defaultModel: "qwen3.8-omni-flash-realtime",
    url: () => "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/models",
    headers: (k) => ({ Authorization: "Bearer " + k }),
    filter: (id) => /omni|realtime/.test(id) },
  muse: { label: "Muse delegate", vendor: "muse", key: false,
    defaultModel: "",
    note: "Muse plans delegated jobs; realtime voice still needs a Live model key." },
};
// Copied from brain live/base.py PRICES ($ per 1M tokens) + PER_MINUTE.
const LIVE_PRICES = {
  "gemini-live-1": { in_audio: 3.00, out_audio: 12.00 },
  "gemini-4-live": { in_audio: 3.00, out_audio: 12.00 },
  "gemini-live-duplex-1": { perMinute: 0.105 },
  "gpt-realtime-2.1": { in_audio: 32.00, out_audio: 64.00 },
  "gpt-realtime-2.1-mini": { in_audio: 10.00, out_audio: 20.00 },
  "qwen3.8-omni-flash-realtime": { in_audio: 0.93, out_audio: 1.87 },
};
// Estimate only: ~25 audio tokens/s in, agent speaking half the minute.
// Frames and tool calls add to it; the brain's usage summary is exact.
function liveCostPerMinute(model) {
  const p = LIVE_PRICES[model];
  if (!p) return null;
  if (p.perMinute) return p.perMinute;
  return (1500 * p.in_audio + 750 * p.out_audio) / 1e6;
}
let live = { on: false, state: "off", startedAt: 0, timer: null };
const LIVE_STATE_LABEL = {
  off: "Talk while it watches and acts",
  connecting: "Connecting to the Live model...",
  listening: "Listening. Talk naturally; it acts as you speak.",
  thinking: "Thinking...",
  acting: "Acting on screen. Talk over it to stop that.",
  speaking: "Speaking. Talk over it to barge in.",
  paused: "Paused. Say something to resume, or Stop.",
  error: "Live hit an error. Task mode still works.",
};
function setLiveState(state) {
  live.state = state;
  $("live-state-label").textContent = LIVE_STATE_LABEL[state] || state;
  document.querySelectorAll("[data-live-chip]").forEach((c) =>
    c.classList.toggle("active", c.dataset.liveChip === state));
  setCompanion(state === "off" ? "idle" : state);
  $("live-toggle").checked = live.on;
  $("live-extra").classList.toggle("hidden", !live.on && state === "off");
  $("live-session-meta").classList.toggle("hidden", !live.on);
  $("live-dot").className = "dot " + (live.on ? "orange" : "grey");
  $("live-disclosure").classList.toggle("hidden", !live.on);
  if (live.on) setStatus(state === "paused" ? "Waiting for you" :
    state[0].toUpperCase() + state.slice(1), state === "paused" ? "amber" : "orange");
  $("live-interrupt").disabled = !live.on;
  $("live-stop").disabled = !live.on;
  renderLiveDisclosure();
}
function liveFeed(role, text) {
  const li = document.createElement("li");
  li.className = "live-feed-" + role;
  const who = document.createElement("strong");
  who.textContent = { user: "You", agent: "Freefall", tool: "Action",
    system: "Live" }[role] || role;
  const body = document.createElement("span");
  body.textContent = " " + text;
  li.append(who, body);
  const feed = $("live-feed");
  feed.appendChild(li);
  feed.scrollTop = feed.scrollHeight;
  while (feed.children.length > 200) feed.firstChild.remove();
}
function renderLiveDisclosure() {
  const p = LIVE_PROVIDERS[settings.liveProvider];
  const model = settings.liveModel || p.defaultModel;
  const cpm = liveCostPerMinute(model);
  $("live-cost-note").textContent = settings.liveProvider === "muse"
    ? p.note
    : `Estimated ~$${cpm ? cpm.toFixed(3) : "?"}/min for ${model} ` +
      "(brain PRICES, audio estimate; frames/tools extra, exact cost " +
      "from session usage).";
  $("live-disclosure").textContent = live.on
    ? `Live is on: microphone and screen frames (~1 fps) stream to ` +
      `${p.label} (${model}). Persistent indicator stays while on.`
    : `Starting Live streams your microphone and screen frames (~1 fps) ` +
      `to ${p.label} (${model || "pick a model"}). Nothing streams ` +
      "before you start it, and it never restarts itself.";
}
function liveTick() {
  const secs = Math.floor((Date.now() - live.startedAt) / 1000);
  $("live-timer").textContent =
    String(Math.floor(secs / 60)).padStart(2, "0") + ":" +
    String(secs % 60).padStart(2, "0");
  const cpm = liveCostPerMinute(settings.liveModel) || 0;
  $("live-cost").textContent =
    `~$${(cpm * secs / 60).toFixed(3)} this session`;
}
async function liveStart() {
  const p = LIVE_PROVIDERS[settings.liveProvider];
  if (settings.liveProvider === "muse") {
    $("live-toggle").checked = false;
    toast("Muse delegates from a Live model; pick one in Settings > Voice");
    liveFeed("system", "Muse has no realtime voice backend. Pick a Live " +
      "model for the conversation; long jobs delegate to Muse as planner.");
    showView("settings"); showPane("voice");
    return;
  }
  live.on = true; live.startedAt = Date.now();
  setLiveState("connecting");
  liveFeed("system", `starting ${p.label} (${settings.liveModel}), ` +
    `voice ${settings.liveSpeak ? "on" : "off"}`);
  clearInterval(live.timer); live.timer = setInterval(liveTick, 1000);
  liveTick();
  try {
    await api("/muse/live", { action: "start",
      provider: `${settings.liveProvider}:${settings.liveModel}`,
      speak: settings.liveSpeak });
    setLiveState("listening");
  } catch (e) {
    // No live endpoint on the agent yet: say so, keep the surface honest.
    liveFeed("system", "agent has no live endpoint yet (" +
      (e.body?.error || e.message) + "). Shell wiring: WASAPI mic PCM to " +
      "brain live.start; see voice/DESIGN.md Live-first section.");
    setLiveState("error");
  }
}
async function liveEnd(reason) {
  if (!live.on) return;
  live.on = false;
  clearInterval(live.timer);
  try { await api("/muse/live", { action: "stop" }); } catch { /* stub */ }
  liveFeed("system", "Live ended" + (reason ? ": " + reason : ""));
  setLiveState("off");
}
async function liveInterrupt() {
  // Barge-in normally happens by talking; this is the button twin.
  liveFeed("system", "interrupted");
  if (live.state === "speaking" || live.state === "acting")
    setLiveState("listening");
  try { await api("/muse/live", { action: "interrupt" }); } catch { /* stub */ }
}
// Shell bridge entry point for brain live.* events.
function handleLiveEvent(ev) {
  if (ev.type === "live.state") {
    live.on = !!ev.data?.on;
    if (ev.data?.error) { liveFeed("system", ev.data.error); setLiveState("error"); }
    else setLiveState(live.on ? "listening" : "off");
  } else if (ev.type === "live.transcript") {
    liveFeed(ev.data.role, ev.data.text);
    if (ev.data.role === "agent" && !ev.data.final) setLiveState("speaking");
  } else if (ev.type === "live.activity") {
    if (ev.data.interrupted) { liveFeed("system", "barge-in: agent cut off"); setLiveState("listening"); }
    else if (ev.data.who === "user" && ev.data.active) setLiveState("listening");
    else if (ev.data.who === "agent") setLiveState(ev.data.active ? "speaking" : "listening");
  } else if (ev.type === "live.tool") {
    liveFeed("tool", `${ev.data.name} ${JSON.stringify(ev.data.args || {})}`);
    setLiveState("acting");
  }
}
window.__freefallLive = { handleLiveEvent, setLiveState, liveFeed };
async function fetchLiveModels() {
  const p = LIVE_PROVIDERS[settings.liveProvider];
  const status = $("live-fetch-status");
  if (!p.url) { status.textContent = p.note; return; }
  const key = $("live-api-key").value.trim();
  if (p.key && !key) { status.textContent = "paste an API key first (not saved here)"; return; }
  status.textContent = "fetching from " + p.label + "...";
  try {
    const res = await fetch(p.url(key), { headers: p.headers(key) });
    if (!res.ok) throw new Error(p.label + " returned " + res.status);
    const body = await res.json();
    const ids = (body.data || body.models || [])
      .map((m) => (m.id || m.name || "").replace(/^models\//, ""))
      .filter((id) => id && p.filter(id)).sort();
    const sel = $("live-model-list"); sel.innerHTML = "";
    for (const id of ids) {
      const o = document.createElement("option");
      o.value = o.textContent = id; sel.appendChild(o);
    }
    status.textContent = ids.length + " live models from " + p.label;
    if (ids.length) { settings.liveModel = ids[0]; $("live-model").value = ids[0]; saveSettings(); renderLiveDisclosure(); }
  } catch (e) {
    status.textContent = "fetch failed: " + e.message +
      " (browser CORS can block this; the shell fetches via the brain)";
  }
}
function bindLive() {
  $("live-provider").value = settings.liveProvider;
  $("live-model").value = settings.liveModel;
  $("live-speak").checked = !!settings.liveSpeak;
  $("live-provider").onchange = (e) => {
    settings.liveProvider = e.target.value;
    const p = LIVE_PROVIDERS[settings.liveProvider];
    if (p.defaultModel) { settings.liveModel = p.defaultModel; $("live-model").value = p.defaultModel; }
    $("live-api-key").disabled = !p.key;
    saveSettings(); renderLiveDisclosure();
  };
  $("live-model").onchange = (e) => {
    settings.liveModel = e.target.value.trim(); saveSettings(); renderLiveDisclosure();
  };
  $("live-model-list").onchange = (e) => {
    settings.liveModel = e.target.value; $("live-model").value = e.target.value;
    saveSettings(); renderLiveDisclosure();
  };
  $("live-speak").onchange = (e) => {
    settings.liveSpeak = e.target.checked;
    const s = $("set-live-speak"); if (s) s.checked = settings.liveSpeak;
    saveSettings();
  };
  $("live-fetch-models").onclick = fetchLiveModels;
  $("live-toggle").onchange = (e) => e.target.checked ? liveStart() : liveEnd();
  $("live-stop").onclick = () => liveEnd("stopped");
  $("live-interrupt").onclick = liveInterrupt;
  $("live-clear-feed").onclick = () => $("live-feed").innerHTML = "";
  $("live-api-key").disabled = !LIVE_PROVIDERS[settings.liveProvider].key;
  setLiveState("off");
}

// ---- onboarding ---------------------------------------------------------
let obStep = 0, obForce = false;
const OB_STEPS = ["welcome", "model", "disclosure", "permissions", "voice", "dry-run"];
const OB_COPY = {
  welcome: ["Talk, it clicks",
    "Freefall hears you, sees the screen and acts while you speak. Setup takes a minute; nothing is sent anywhere until you agree."],
  model: ["Pick a model",
    "Any provider works. Your key goes to Windows Credential Manager and is handed only to the brain on this PC."],
  disclosure: ["What is sent, and to whom",
    "Nothing leaves this PC until you agree."],
  permissions: ["Let Freefall see, hear and act",
    "Each of these is used only while Freefall is working for you."],
  voice: ["Talk to it",
    "Hold Ctrl+Space from any app, or turn on Live and just talk. Pick a speech model to keep your voice on this PC."],
  "dry-run": ["Try it safely",
    "A dry run on your real screen. It plans and clicks nothing."],
};
function startOnboarding(force = false) {
  obForce = force; obStep = 0;
  $("onboarding").classList.remove("hidden");
  renderOnboarding();
}
async function endOnboarding() {
  localStorage.setItem(LS_ONBOARDED, "1");
  const key = document.querySelector("#ob-key")?.value.trim();
  if (key) await shell("store_key",
    { vendor: settings.provider, key }); // Credential Manager only
  await autoSetup();
  $("onboarding").classList.add("hidden");
  saveSettings(); renderMode(); refreshStatus();
}
function renderOnboarding() {
  const step = OB_STEPS[obStep];
  $("ob-step").textContent = `Step ${obStep + 1} of ${OB_STEPS.length}`;
  $("ob-dashes").innerHTML = OB_STEPS.map((_, i) =>
    `<i class="${i < obStep ? "done" : i === obStep ? "now" : ""}"></i>`).join("");
  $("ob-title").textContent = OB_COPY[step][0];
  $("ob-subtitle").textContent = OB_COPY[step][1];
  $("ob-back").style.visibility = obStep === 0 ? "hidden" : "";
  $("ob-next").textContent = step === "disclosure" ? "I understand"
    : obStep === OB_STEPS.length - 1 ? "Done" : "Continue";
  const body = $("ob-body");
  if (step === "welcome") {
    $("ob-next").disabled = false;
    body.innerHTML = `<p class="ob-note">Live voice and screen, acting mid-sentence.
      Talk over it to interrupt. Esc twice stops everything, always.</p>
      <label class="check"><input type="checkbox" id="ob-autostart" ${settings.autostart ? "checked" : ""}>
      Open Freefall at login</label>`;
    body.querySelector("#ob-autostart").onchange = (e) => {
      settings.autostart = e.target.checked;
      const el = $("set-autostart"); if (el) el.checked = settings.autostart;
      saveSettings();
    };
  }
  if (step === "voice") {
    $("ob-next").disabled = false;
    body.innerHTML = `
      <label class="field-label" for="ob-stt">Speech model</label>
      <select id="ob-stt" class="text-field">
        <option value="local">On this PC (Whisper / Parakeet)</option>
        <option value="cloud">Cloud speech model</option>
        <option value="browser">Browser speech (prototype)</option>
      </select>
      <label class="check"><input type="checkbox" id="ob-spoken" ${settings.spoken ? "checked" : ""}>
      Speak replies out loud</label>
      <p class="ob-note">Answers also appear written on screen. The microphone
      is open only while you hold the talk key, or while Live is on.</p>`;
    const stt = body.querySelector("#ob-stt");
    stt.value = settings.stt;
    stt.onchange = () => { settings.stt = stt.value;
      const el = $("set-stt"); if (el) el.value = settings.stt; saveSettings(); };
    body.querySelector("#ob-spoken").onchange = (e) => {
      settings.spoken = e.target.checked;
      const el = $("set-spoken"); if (el) el.checked = settings.spoken;
      saveSettings();
    };
  }
  if (step === "disclosure") {
    body.innerHTML = `<p>Talk or type, and Freefall acts on this computer: it sees the
      screen, plans clicks and keys, and asks before anything that sends,
      deletes, pays, or enters credentials.</p>
      <p>While a task runs, screen frames, your task text and the target
      app's text go to the planner you pick next. With Muse as planner or
      a local/demo model, no hosted model service gets them. Password
      values are never read or sent. No telemetry. Esc twice stops
      everything, and dry-run is always the default.</p>
      <label class="check"><input type="checkbox" id="ob-accept">
      I understand what is sent, and to whom</label>`;
    $("ob-next").disabled = true;
    body.querySelector("#ob-accept").onchange = (e) =>
      $("ob-next").disabled = !e.target.checked;
  }
  if (step === "model") {
    $("ob-next").disabled = false;
    const cards = Object.entries(PROVIDERS).map(([id, p]) => `
      <label class="model-card"><input type="radio" name="ob-provider"
        value="${id}" ${settings.provider === id ? "checked" : ""}>
        <strong>${p.label}</strong><div class="muted">${p.note || ""}</div>
      </label>`).join("");
    body.innerHTML = `
      <div class="ob-provider-row">
        <select id="ob-provider-select" class="text-field" aria-label="Provider">
          ${Object.entries(PROVIDERS).map(([id, p]) =>
            `<option value="${id}" ${settings.provider === id ? "selected" : ""}>${p.label}</option>`).join("")}
        </select>
        <input id="ob-model-top" class="text-field grow" value="${settings.model}"
          placeholder="model" aria-label="Model">
      </div>
      <p class="ob-note" id="ob-provider-note"></p>
      <details><summary class="fineprint">All planner options</summary>${cards}</details>
      <div id="ob-login" class="row hidden">
        <button id="ob-login-btn" class="secondary-btn">Sign in with ChatGPT</button>
        <span class="muted">Official Codex browser login, run by the shell.</span></div>
      <label class="field-label" for="ob-key">API key (key providers only)</label>
      <input id="ob-key" class="text-field" type="password" autocomplete="off"
        placeholder="Credential Manager in the shell; never saved here">
      <label class="field-label" for="ob-base">Base URL (custom / local)</label>
      <input id="ob-base" class="text-field" value="${settings.baseUrl}">
      <div class="row"><button id="ob-fetch" class="secondary-btn">Fetch models</button>
      <input id="ob-search" class="text-field grow" placeholder="search models" class="grow">
      <span id="ob-fetch-status" class="muted"></span></div>
      <ul id="ob-model-list"></ul>
      <label class="field-label" for="ob-model">Model id</label>
      <input id="ob-model" class="text-field" value="${settings.model}">`;
    const sync = () => {
      settings.provider = body.querySelector(
        'input[name="ob-provider"]:checked').value;
      body.querySelector("#ob-provider-select").value = settings.provider;
      body.querySelector("#ob-provider-note").textContent =
        PROVIDERS[settings.provider].note ||
        "Fetch its model list with your key, then pick one.";
      body.querySelector("#ob-login").classList.toggle("hidden",
        !PROVIDERS[settings.provider].login);
      body.querySelector("#ob-key").disabled =
        !PROVIDERS[settings.provider].key;
    };
    body.querySelectorAll('input[name="ob-provider"]')
      .forEach((r) => r.onchange = sync);
    body.querySelector("#ob-provider-select").onchange = (e) => {
      body.querySelector(
        `input[name="ob-provider"][value="${e.target.value}"]`).checked = true;
      sync();
    };
    body.querySelector("#ob-model-top").onchange = (e) => {
      settings.model = e.target.value.trim();
      body.querySelector("#ob-model").value = settings.model;
    };
    sync();
    body.querySelector("#ob-login-btn").onclick = () =>
      toast("Shell stub: starts the official Codex browser login.");
    body.querySelector("#ob-fetch").onclick = async () => {
      settings.baseUrl = body.querySelector("#ob-base").value.trim();
      try {
        const models = await fetchModels(settings.provider,
          body.querySelector("#ob-key").value.trim(), settings.baseUrl,
          body.querySelector("#ob-fetch-status"));
        const list = body.querySelector("#ob-model-list");
        const draw = (f = "") => {
          list.innerHTML = "";
          for (const m of models.filter((x) =>
              x.id.toLowerCase().includes(f.toLowerCase())).slice(0, 60)) {
            const li = document.createElement("li");
            const b = document.createElement("button");
            b.textContent = m.id; b.className = "link-btn";
            b.onclick = () => { settings.model = m.id;
              body.querySelector("#ob-model").value = m.id;
              body.querySelector("#ob-model-top").value = m.id; };
            li.appendChild(b);
            for (const badge of modelBadges(m)) {
              const s = document.createElement("span");
              s.className = "badge"; s.textContent = badge; li.appendChild(s);
            }
            list.appendChild(li);
          }
        };
        draw();
        body.querySelector("#ob-search").oninput = (e) => draw(e.target.value);
      } catch (e) {
        body.querySelector("#ob-fetch-status").textContent =
          "fetch failed: " + e.message;
      }
    };
    body.querySelector("#ob-model").onchange = (e) =>
      settings.model = e.target.value.trim();
  }
  if (step === "permissions") {
    $("ob-next").disabled = false;
    body.innerHTML = `
      <ul>
      <li><strong>Screen capture</strong>: Windows draws a yellow border
      around what is shared, only while a task runs.</li>
      <li><strong>Accessibility (UI Automation)</strong>: reads the target
      app's controls so Freefall can press and type without guessing.
      Password fields are never read.</li>
      <li><strong>Input</strong>: Background mode never moves your pointer.
      Drive mode uses real mouse/keyboard only with your consent.</li>
      <li><strong>Microphone</strong>: only while you hold
      ${settings.ptt}, unless Live mode is on.</li></ul>
      <p class="muted">The shell checks these in Doctor and names the exact
      Windows setting when one is missing.</p>`;
  }
  if (step === "dry-run") {
    $("ob-next").disabled = false;
    body.innerHTML = `<p>A dry run on your real screen: Freefall plans "scroll down" and
      shows what it would do. It clicks nothing and needs no key.</p>
      <button id="ob-dryrun" class="primary-btn">Run the dry run</button>
      <pre id="ob-dryrun-log"></pre>`;
    body.querySelector("#ob-dryrun").onclick = async () => {
      const out = body.querySelector("#ob-dryrun-log");
      out.textContent = "sending...";
      await sendTask("scroll down", "dry-run", "");
      out.textContent = agentOnline
        ? "sent to the agent; watch Now in the popover."
        : "agent offline, saved to history. Start the agent and run it from History.";
    };
  }
}
function bindOnboarding() {
  $("ob-back").onclick = () => { if (obStep > 0) { obStep--; renderOnboarding(); } };
  $("ob-skip").onclick = endOnboarding;
  $("ob-next").onclick = () => {
    saveSettings();
    if (obStep === OB_STEPS.length - 1) endOnboarding();
    else { obStep++; renderOnboarding(); }
  };
}

// ---- init ----------------------------------------------------------------
function showView(name) {
  document.querySelectorAll(".view").forEach((v) =>
    v.classList.toggle("active", v.id === "view-" + name));
  document.querySelectorAll("#tabs button").forEach((x) =>
    x.classList.toggle("active", x.dataset.view === name));
}
function showPane(name) {
  document.querySelectorAll("#settings-nav button").forEach((b) =>
    b.classList.toggle("active", b.dataset.pane === name));
  document.querySelectorAll("[data-pane-body]").forEach((p) =>
    p.classList.toggle("active", p.dataset.paneBody === name));
  $("settings-title").textContent =
    name[0].toUpperCase() + name.slice(1);
  if (name === "doctor") runDoctor();
}
function init() {
  document.querySelectorAll("#tabs button").forEach((b) => {
    b.onclick = () => showView(b.dataset.view);
  });
  document.querySelectorAll("[data-goto]").forEach((b) => {
    b.onclick = () => showView(b.dataset.goto);
  });
  $("open-settings").onclick = () => showView("settings");
  document.querySelectorAll("#settings-nav button").forEach((b) => {
    b.onclick = () => showPane(b.dataset.pane);
  });
  $("quit-btn").onclick = async () => {
    await stopAll();
    try { window.close(); } catch { /* browser console */ }
    toast("Stopped. Close the window to quit.");
  };
  document.querySelectorAll("#mode-picker button").forEach((b) => {
    b.onclick = () => {
      settings.mode = b.dataset.mode;
      if (settings.mode === "background" && currentScope() !== "private") {
        settings.scope = "private";
        document.querySelector('input[name="scope"][value="private"]').checked = true;
      }
      saveSettings(); renderMode();
    };
  });
  document.querySelectorAll('input[name="scope"]').forEach((r) => {
    r.checked = r.value === settings.scope;
    r.onchange = () => { settings.scope = r.value; saveSettings(); renderMode(); };
  });
  $("private-app").value = settings.privateApp;
  $("private-app").onchange = (e) => {
    settings.privateApp = e.target.value.trim(); saveSettings();
  };
  $("drive-consent").onchange = (e) => {
    settings.driveConsent = e.target.checked; saveSettings();
  };
  $("send-task").onclick = () => sendTask($("ask").value, settings.mode,
    currentScope() === "private" || settings.mode === "background"
      ? $("private-app").value.trim() : "");
  $("ask").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { $("send-task").click(); $("ask").value = ""; }
  });
  $("global-stop").onclick = stopAll;
  $("remote-stop").onclick = stopAll;
  $("clear-log").onclick = () => $("task-log").textContent = "";
  document.querySelectorAll("[data-ink]").forEach((b) =>
    b.onclick = () => drawInk(b.dataset.ink));
  buildCompanionStates();

  $("remote-agent-url").value = settings.agentUrl;
  // Sign in with Muse: code/state from relay-status via muse_agent.
  async function refreshMuseSignIn() {
    try {
      const st = await api("/muse/relay-status", null, 3500);
      const conn = st.connected_to_muse;
      $("muse-signin-connected").classList.toggle("hidden", !conn);
      $("muse-signin-waiting").classList.toggle("hidden", !!conn);
      $("muse-connect").classList.toggle("hidden", !!conn);
      if (conn) {
        $("muse-connected-detail").textContent =
          `Scopes: ${(conn.scopes || []).join(", ")} · expires ` +
          new Date(conn.expires_at * 1000).toLocaleTimeString();
        $("muse-signin-status").textContent = "connected";
      } else {
        const code = st.login_code || "----";
        $("muse-login-code").textContent = code;
        $("muse-code-inline").textContent = code;
        $("muse-code-expiry").textContent = st.login_code_expires_at
          ? "expires " + new Date(st.login_code_expires_at * 1000)
              .toLocaleTimeString() : "";
        $("muse-signin-status").textContent =
          st.sign_in_state === "awaiting_confirm"
            ? "Muse approved, confirm here"
            : st.connected ? "waiting for Muse"
            : st.error ? "relay error: " + st.error
            : "relay agent offline (see Doctor)";
        $("muse-signin-status").title =
          (st.log_tail || []).join("\n");
      }
    } catch (e) {
      $("muse-signin-status").textContent =
        "agent unreachable: " + (e.message || e);
    }
  }
  refreshMuseSignIn();
  setInterval(refreshMuseSignIn, 3000);
  $("muse-connect").onclick = async () => {
    await api("/muse/relay-command", { action: "new_code" }).catch(() => {});
    toast("New login code requested");
    setTimeout(refreshMuseSignIn, 1500);
  };
  $("muse-revoke").onclick = async () => {
    await api("/muse/relay-command", { action: "revoke" }).catch(() => {});
    toast("Muse disconnected");
    setTimeout(refreshMuseSignIn, 1500);
  };
  $("muse-copy-code").onclick = async () => {
    const code = $("muse-login-code").textContent;
    try { await navigator.clipboard.writeText(code); toast("Code copied"); }
    catch { toast(code); }
  };
  $("remote-connect").onclick = async () => {
    settings.agentUrl = $("remote-agent-url").value.trim();
    $("set-agent-url").value = settings.agentUrl;
    saveSettings();
    // Pairing code is collected for the relay flow; muse_agent.py does
    // not validate it yet, session approval happens on the laptop.
    const code = $("muse-login-code")?.textContent.trim();
    const ok = await refreshStatus();
    toast(ok ? "Connected" + (code ? " (pairing code noted, agent approval still applies)" : "")
             : "Agent unreachable");
  };
  $("remote-send").onclick = () => sendTask($("remote-task").value,
    $("remote-mode").value, $("remote-private").value.trim());
  $("planner-poll").onchange = (e) => {
    pollingPlanner = e.target.checked;
    if (pollingPlanner) plannerPollLoop();
  };
  $("planner-submit").onclick = submitPlan;
  document.querySelectorAll("[data-insert]").forEach((b) => {
    b.onclick = () => {
      const ta = $("planner-reply");
      ta.value += (ta.value && !ta.value.endsWith("\n") ? "\n" : "") +
        b.dataset.insert;
      ta.focus();
    };
  });
  $("history-clear").onclick = () => { history = []; saveHistory(); renderHistory(); };
  $("doctor-run").onclick = runDoctor;

  bindSettings();
  bindLive();
  bindPTT();
  bindOnboarding();
  renderMode();
  renderHistory();
  setCompanion("idle");
  autoSetup();
  refreshStatus();
  setInterval(refreshStatus, 6000);
  if (!localStorage.getItem(LS_ONBOARDED)) startOnboarding();
}
init();
