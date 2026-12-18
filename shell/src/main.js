// Nimbus Windows shell frontend — macOS Nimbus popover, exactly:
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
const LS_SETTINGS = "nimbus.settings.v1";
const LS_HISTORY = "nimbus.history.v1";
const LS_ONBOARDED = "nimbus.onboarded.v1";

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
  pairingPollLoop();
  for (let attempt = 0; ; attempt++) {
    try {
      applyProfile(await nativeModel({action:"current"}));
      return;
    } catch {
      if (attempt >= 5) $("model-current").textContent = "Reconnecting to the Nimbus helper…";
      await new Promise(r => setTimeout(r, attempt < 10 ? 500 : 3000));
    }
  }
}
let pairingPolling = false;
async function pairingPollLoop() {
  if (pairingPolling) return;
  pairingPolling = true;
  let last = null;
  while (true) {
    try {
      const data = await api("/muse/pairing-pending", null, 3500);
      const req = data.pending;
      if (req?.id && req.id !== last && !data.decided) {
        last = req.id;
        const scopes = req.requested_scopes || [];
        const pairing = req.source === "relay";
        const text = req.question || (pairing
          ? "Allow Muse to see your screen and tasks? " +
            (scopes.includes("drive") ? "Drive requested. Each task still needs permission." : "Dry runs and guidance only.")
          : "Allow this task? " + (req.text || ""));
        // Native watcher shows the window even when JS timers are suspended.
        await new Promise(resolve => showConfirm(text, async approve => {
          try {
            const reply = tauriInvoke
              ? JSON.parse(await tauriInvoke("pairing_decide",{id:req.id,approve,scopes:scopes.join(",")}))
              : await api("/muse/pairing-decision",{id:req.id,approve,scopes});
            if (!reply.ok || reply.approved !== approve) throw new Error(reply.error || "expired");
            toast(!approve ? "Declined" : pairing ? "Approved. Waiting for Muse…" : "Approved");
          } catch (err) {
            const msg = String(err).includes("owner_only")
              ? "Another Nimbus instance owns this connection. Close both and restart."
              : "Approval expired or failed. Request a new Muse code.";
            $("model-message").textContent = msg;
            toast(msg);
          } finally { resolve(); }
        },req.seconds));
      }
    } catch { /* Startup and shutdown can temporarily interrupt polling. */ }
    await new Promise(r=>setTimeout(r,350));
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
function toast(msg) {  // in-app notification pill only, no Windows toast
  uiSound(/pair|connect/i.test(msg)?"pairing":/fail|error|could not/i.test(msg)?"error":"done");
  const t = $("toast"); t.innerHTML='<span class="orb mini"></span><span></span>';
  t.lastChild.textContent = msg; t.classList.remove("hidden");
  clearTimeout(toast._t); toast._t=setTimeout(() => t.classList.add("hidden"), 3200);
}
let _audio=null;
function uiSound(kind){
  if(settings.sounds===false)return;
  try{
    _audio=_audio||new (window.AudioContext||window.webkitAudioContext)();
    const notes={listening:[660,880],heard:[880],thinking:[520],done:[660,990],
      error:[220,180],confirm:[740,740],pairing:[587,880,1175]}[kind]||[660];
    const vol=(settings.soundVolume??50)/100*0.12;
    notes.forEach((f,i)=>{const o=_audio.createOscillator(),g=_audio.createGain();
      o.type="sine";o.frequency.value=f;g.gain.setValueAtTime(0,_audio.currentTime+i*.09);
      g.gain.linearRampToValueAtTime(vol,_audio.currentTime+i*.09+.02);
      g.gain.exponentialRampToValueAtTime(.0001,_audio.currentTime+i*.09+.22);
      o.connect(g).connect(_audio.destination);o.start(_audio.currentTime+i*.09);
      o.stop(_audio.currentTime+i*.09+.25);});
  }catch{}
}
function logLine(msg) {
  const el = $("task-log");
  el.textContent += `[${new Date().toLocaleTimeString()}] ${msg}\n`;
  el.scrollTop = el.scrollHeight;
}

// ---- agent API -------------------------------------------------------
let plannerUrl = "";
async function api(path, data, timeoutMs = 8000) {
  if (tauriInvoke && !plannerUrl) plannerUrl = await tauriInvoke("planner_url");
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const res = await fetch((tauriInvoke ? plannerUrl : settings.agentUrl.replace(/\/$/, "")) + path, {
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
  const p = PROVIDERS[settings.provider] || PROVIDERS.muse;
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
    if (Array.isArray(s.log) && s.log.length)
      $("task-log").dataset.agentLog = s.log.join("\n");
  } catch {
    agentOnline = false;
    setStatus("Waiting for you", "amber");
    $("agent-status").title = "agent offline";
    $("sending-line").classList.add("hidden");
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
  if (mini) mini.className = "orb " + state;
  const drop = $("companion-drop");
  if (drop) {
    drop.className = "orb big " + state;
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
  const ink = "#4aaafb";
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
function renderMode(){
  $("private-row").classList.toggle("hidden",settings.scope!=="private");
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
  renderSteps([{status:"active",text:"Working"}]);
}
function nowFinish(ok,note){
  clearInterval(nowTimer);
  renderSteps([{status:ok?"done":"failed",text:note}]);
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
      const done = !h.failed && !/offline|denied|failed/.test(h.status);
      li.innerHTML = `<span class="glyph" style="width:17px;height:17px;border-radius:50%;
        display:grid;place-items:center;font-size:9px;font-weight:800;
        color:var(--canopy);background:var(--canopy-soft)">${done ? "\u2713" : "\u2715"}</span>
        <span class="hist-title"></span><span class="hist-meta"></span>`;
      li.children[1].textContent = h.text;
      li.children[1].title = `${new Date(h.ts).toLocaleString()} · ${h.mode}` +
        (h.private ? ` · private ${h.private}` : "") + ` · ${h.status}`;
      li.children[2].textContent = (h.mode==="dry-run"?"Preview · ":"")+ago(h.ts);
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
let session="", sessionTarget="", starting=false, activeTurn=0, nextTurn=0, showUntil=0, pollLoop=false;
let previousHeight=0, previousSheet=false, messageTimer, previewTick=0;
const visible = id => !$(id).hidden;
function sizeBar() {
  const sheet=document.body.classList.contains("sheet-open");
  let h=sheet?716:126;
  if (!sheet) {
    // Measure the real DOM instead of guessing heights: consent/confirm
    // cards vary with text length and font scaling, and a guessed height
    // clipped the Confirm/Cancel buttons off the bottom of the window.
    let bottom=117; // capsule + orb
    for (const id of ["turn-message","quick-menu","live-consent","preview-panel","call-card"]) {
      if (visible(id)) bottom=Math.max(bottom,$(id).getBoundingClientRect().bottom);
    }
    if (!$("confirm-pill").classList.contains("hidden"))
      bottom=Math.max(bottom,$("confirm-pill").getBoundingClientRect().bottom);
    h=Math.max(126,Math.ceil(bottom)+14);
  }
  if(h!==previousHeight || sheet!==previousSheet) {
    previousHeight=h; previousSheet=sheet;
    // If the native resize fails, forget the cached height so the next
    // sizeBar() retries instead of leaving the card clipped forever.
    shell("pill_size",{height:h,sheet}).then(r=>{ if(r===null&&tauriInvoke) previousHeight=0; });
  }
}
function closeExtras(){
  ["quick-menu","live-consent","preview-panel"].forEach(id=>$(id).hidden=true);
  $("frame-local").removeAttribute("src");
  sizeBar();
}
function message(text,duration=3500) {
  clearTimeout(messageTimer);
  $("turn-message").textContent=text;
  $("turn-message").hidden=!text;
  showUntil=Date.now()+duration;
  sizeBar();
  if(duration)messageTimer=setTimeout(()=>{$("turn-message").hidden=true;sizeBar();},duration);
}
function idleHint() {
  $("command").placeholder=session ? "Listening…" : "Control computer";
}
function resetVoice(){
  session="";starting=false;
  $("control").classList.remove("hearing","muted-mic");
  $("screen-state").hidden=true;
  $("microphone").title="Start Live";
  $("microphone").setAttribute("aria-label","Start Live");
  $("cloud-button").style.removeProperty("--pulse");
  closeExtras(); idleHint();
}
async function endControl(){
  const hadSession=session||starting;
  nextTurn++; activeTurn=0;
  clearInterval(logPoll);
  if(!$("confirm-pill").classList.contains("hidden"))$("confirm-cancel").click();
  resetVoice();
  try {
    if(tauriInvoke) await nativeModel({action:"end"});
    else await api("/muse/stop",{});
    message(hadSession?"Mic and screen off":"Stopped",1750);
  }catch{message("Connection lost. Press Esc twice to stop.",6000);}
}
function requestLive(){
  logLine("mic clicked (session=" + (session ? "on" : "off") + ")");
  if(starting){message("Starting microphone…");return;}
  if(session){
    nativeModel({action:"mute",session}).catch(()=>endControl());
    return;
  }
  closeExtras();
  if(localStorage.getItem("nimbus.liveConsent")==="1"){beginVoice();return;}
  if(settings.scope==="private"&&!settings.privateApp){message("Choose an app in Settings → Privacy first.");return;}
  const where=settings.scope==="private"?settings.privateApp:"your primary display";
  $("live-notice").textContent=(callMode?"Call Muse: your voice goes over the paired relay to Muse, who replies aloud and can act. ":"")+"Windows listens on this PC and captures "+where+". "+(PROVIDERS[settings.provider]?.label || "Your assistant")+" receives task text and screen frames for AI tasks. Browser searches go directly to the site.";
  $("turn-message").hidden=true;
  $("live-consent").hidden=false;sizeBar();
  $("consent-yes").focus();
}
let callMode=false;
async function beginVoice(){
  if(starting||session)return;
  starting=true;closeExtras();message("Starting microphone and screen…",0);
  $("control").classList.add("hearing"); setCompanion("listening");
  logLine("voice start requested"); uiSound("listening");
  sessionTarget=settings.scope==="private"?settings.privateApp:"";
  try {
    const result=await nativeModel({action:callMode?"call_start":"start",private:sessionTarget});
    if(callMode){$("call-card").hidden=false;sizeBar();}
    if(!starting){await nativeModel({action:"end"});return;}
    session=result.token;starting=false;
    pollVoice();
  }catch(e){resetVoice();setCompanion("error");
    logLine("voice start failed: " + (e.message||e));
    uiSound("error"); message("Mic failed: "+(e.message||String(e)),8000);}
}
async function pollVoice(){
  if(pollLoop)return;
  pollLoop=true;
  let first=true;
  try{
    while(session){
      const token=session;
      const preview=visible("preview-panel") && Date.now()>previewTick;
      if(preview)previewTick=Date.now()+600;
      const s=await nativeModel({action:"listen",session,preview});
      if(token!==session)continue;
      if(s.ended){resetVoice();message(s.reason);break;}
      if(preview&&s.preview&&visible("preview-panel"))$("frame-local").src="data:image/jpeg;base64,"+s.preview;
      $("screen-state").hidden=!s.frames;
      $("screen-state").title="Local screen preview · "+s.frames+" frames";
      $("control").classList.toggle("hearing",s.listening); $("mic-indicator").hidden=!s.listening||s.muted; $("mic-indicator").textContent=s.muted?"○ Mic muted":"● Mic on";
      $("control").classList.toggle("muted-mic",s.muted);
      $("microphone").title=s.muted?"Resume microphone":"Mute microphone";
      $("microphone").setAttribute("aria-label",$("microphone").title);
      $("cloud-button").style.setProperty("--level",Math.min(22,6+s.level*.35)+"px");
      $("cloud-button").style.setProperty("--pulse",String(1+Math.min(.12,s.level/420)));
      if(!activeTurn)$("command").placeholder=s.muted?"Mic muted":s.partial||(s.listening?"Listening…":"Starting…");
      if(first&&s.listening&&s.frames){first=false;message("Listening · say “open YouTube”",2200);}
      if(s.call_state)setCompanion(s.call_state==="speaking"?"working":s.call_state==="thinking"?"thinking":"listening");
      for(const [kind,words] of s.events){
        if(kind==="muse"||kind==="heard"){ uiSound(kind==="muse"?"done":"heard");
          const b=document.createElement("div");b.className="bubble "+kind;b.textContent=words;
          $("call-transcript").appendChild(b);$("call-card").hidden=false;sizeBar();continue;}
        if(kind!=="command"){if(!activeTurn)message(words,1300);continue;}
        if(/^(stop|stop listening|end session|cancel task)[.!]?$/i.test(words.trim())){await endControl();break;}
        if(!$("confirm-pill").classList.contains("hidden")){
          if(/^(yes|yeah|allow|confirm|ok|okay|do it)[.!]?$/i.test(words.trim()))$("confirm-now").click();
          else if(/^(no|nope|cancel|deny|dont|don't)[.!]?$/i.test(words.trim()))$("confirm-cancel").click();
          continue;
        }
        if(document.body.classList.contains("sheet-open")) continue;
        if(activeTurn){message("Say “stop” to interrupt the current task.");continue;}
        sendTask(words);
      }
      await new Promise(r=>setTimeout(r,150));
    }
  }catch(e){await endControl();message(e.message||"Voice disconnected");}
  finally{pollLoop=false;}
}
function bindControl(){
  $("handle").onmousedown=()=>shell("drag_pill");
  $("microphone").onclick=requestLive;
  $("consent-no").onclick=closeExtras;
  $("consent-yes").onclick=()=>{localStorage.setItem("nimbus.liveConsent","1");beginVoice();};
  $("end-control").onclick=endControl;
  $("cloud-button").onclick=()=>{
    const opening=!visible("quick-menu");
    closeExtras();$("quick-menu").hidden=!opening;sizeBar();
  };
  $("screen-state").onclick=()=>{
    const opening=!visible("preview-panel");
    closeExtras();$("preview-panel").hidden=!opening;sizeBar();
  };
  $("hide-preview").onclick=closeExtras;
  $("menu-call").onclick=()=>{callMode=true;closeExtras();requestLive();};
  $("call-end").onclick=async()=>{callMode=false;$("call-card").hidden=true;await endControl();};
  $("call-interrupt").onclick=()=>nativeModel({action:"mute",session}).catch(()=>{});
  $("menu-model").onclick=openModels;
  $("menu-history").onclick=()=>showView("history");
  $("menu-settings").onclick=()=>{showView("settings");showPane("general");};
  $("capsule-settings").onclick=()=>{showView("settings");showPane("general");};
  $("menu-quit").onclick=async()=>{await endControl();shell("quit_nimbus");};
  $("command").onkeydown=e=>{
    if(e.key==="Enter"&&!e.isComposing&&!activeTurn){
      const text=e.target.value.trim();
      if(text){e.target.value="";closeExtras();sendTask(text);}
    }
    if(e.key==="Escape")closeExtras();
  };
  sizeBar();
}
function recordResult(text,mode,note,ok){
  activeTurn=0;
  nowFinish(ok,note);idleHint();message(note,ok?3500:6500);
  addHistory({text,mode,status:note,failed:!ok});
}
async function sendTask(text){
  text=(text||"").trim();
  if(!text||activeTurn)return;
  const turn=++nextTurn;activeTurn=turn;
  const mode=session?"Live":"Request";
  const target=session?sessionTarget:settings.scope==="private"?settings.privateApp:"";
  if(settings.scope==="private"&&!target){recordResult(text,mode,"Choose a private app in Settings first.",false);return;}
  nowStart(text);$("command").placeholder=text;
  message(text,0);
  try{
    const r=await nativeModel({action:"local",text,session,private:target});
    if(turn!==nextTurn)return;
    if(r.instant){recordResult(text,mode,r.note,true);return;}
    if(!r.ok)throw Error(r.error||"Request declined");
    message("Working on “"+text+"”",0);
    let seen=0;
    while(turn===nextTurn){
      await new Promise(resolve=>setTimeout(resolve,260));
      if(turn!==nextTurn)return;
      const s=await api("/muse/status",null,3500);
      if(turn!==nextTurn)return;
      if(s.run_id!==r.run_id)throw Error("Task changed. Check the current window.");
      const lines=s.log||[];
      for(;seen<lines.length;seen++)logLine(lines[seen]);
      if(s.task_running)continue;
      const problem=lines.find(x=>/ok=false|brain error|stopped:|^error:|confirm false/i.test(x));
      const said=lines.filter(x=>x.startsWith("say: ")).at(-1)?.slice(5);
      if(problem||s.exit_code!==0) throw Error(problem||lines.at(-1)||"The task stopped.");
      if(s.previewed||r.mode==="dry-run")recordResult(text,mode,"Preview only. No input was sent.",true);
      else if(s.executed)recordResult(text,mode,said||("Sent "+s.executed+" input action"+(s.executed===1?"":"s")+"."),true);
      else recordResult(text,mode,said||"No action was taken. Try a more specific request.",!!said);
      return;
    }
  }catch(e){
    if(turn!==nextTurn)return;
    const reason=e.message||String(e);
    recordResult(text,mode,reason==="drive_denied"?"Control declined. Nothing changed.":reason,false);
  }
}
let logPoll=null;
async function stopAll(){await endControl();}

// ---- provider-agnostic model fetching --------------------------------
// The key is read from the password field at click time, sent only to the
// selected provider, and never persisted. In the Tauri shell this fetch
// goes through the brain (no browser CORS limits); here some providers
// may refuse browser calls, which is reported plainly.
const PROVIDERS = {
  muse:{label:"Muse"},chatgpt:{label:"ChatGPT"},openai:{label:"OpenAI API"},
  anthropic:{label:"Anthropic"},claude:{label:"Claude"},gemini:{label:"Gemini"},local:{label:"Local"},
  custom:{label:"Custom server"},openrouter:{label:"OpenRouter"},
  deepseek:{label:"DeepSeek"},demo:{label:"Offline demo"}
};
let draft = "muse", busy = false;
async function nativeModel(data) {
  if (!tauriInvoke) throw Error("Open the Windows app to connect.");
  const r = JSON.parse(await tauriInvoke("model_action",{data}));
  if (r.error) throw Error(r.error);
  return r;
}
function applyProfile(data) {
  Object.assign(settings,data,{decider:"local"});
  saveSettings();
  $("model-current").textContent = "Using " + PROVIDERS[data.provider].label +
    (["muse","demo"].includes(data.provider) ? "" : " · "+data.model);
  $("sending-text").textContent = sendingText();
  chooseSource(data.provider);
}
function chooseSource(id) {
  if (busy) return;
  draft = id;
  const more = !["muse","chatgpt"].includes(id);
  document.querySelectorAll("[data-source]").forEach(b=>
    b.setAttribute("aria-pressed",String(b.dataset.source===(more?"more":id))));
  if (more) $("set-provider").value=id;
  $("picker-muse").classList.toggle("hidden",id!=="muse");
  $("picker-other").classList.toggle("hidden",!more);
  $("key-field").hidden=["local","demo","claude"].includes(id);
  $("claude-field").hidden=id!=="claude";
  $("server-field").hidden=!["local","custom"].includes(id);
  $("set-api-key").value="";
  $("set-base-url").value=id===settings.provider && settings.baseUrl ? settings.baseUrl :
    id==="local" ? "http://127.0.0.1:11434/v1" : "";
  $("model-message").textContent="";
  $("picker-hint").textContent = ({
    muse:"",demo:"Try the interface offline. Dry runs only.",
    chatgpt:"Sign in with your ChatGPT account. Nimbus uses the first available model. Screen and task data go to OpenAI.",
    local:"Start Ollama or LM Studio on this PC. Nimbus will find your models.",
    openai:"API usage is billed separately from ChatGPT. Screen and task data go to OpenAI."
  })[id] ?? "This service receives your screen and task when you run a task.";
  delete $("connect-service").dataset.reuse;
  if (id==="chatgpt") api("/muse/login/status",{}).then(data=>{
    if (draft==="chatgpt" && !busy && data.login?.chatgpt) {
      $("connect-service").dataset.reuse="yes";
      $("connect-service").textContent="Use signed-in ChatGPT";
    }
  }).catch(()=>{});
  $("connect-service").hidden=id==="muse" && settings.provider==="muse";
  $("connect-service").textContent=id==="chatgpt"?"Sign in with ChatGPT":
    id==="demo"?"Use offline demo":id==="muse"?"Use Muse":"Connect and use";
  $("model-advanced").open=false;
  $("model-advanced").hidden=id!==settings.provider || ["muse","demo"].includes(id);
  $("choose-model").replaceChildren(new Option(settings.model,settings.model));
}
function openModels() {
  showView("settings"); showPane("models");
  chooseSource(settings.provider);
}
function bindPicker() {
  document.querySelectorAll("[data-source]").forEach(b=>b.onclick=()=>
    chooseSource(b.dataset.source==="more"?$("set-provider").value:b.dataset.source));
  $("set-provider").onchange=e=>chooseSource(e.target.value);
  $("picker-done").onclick=()=>showView("popover");
  const request = async (action,model="")=>{
    if(busy) return;
    busy=true;
    const provider=draft;
    const controls=document.querySelectorAll("#picker button, #picker select, #picker input");
    controls.forEach(x=>x.disabled=true);
    const message=$("model-message");
    message.textContent="Connecting…";
    try {
      if (provider==="claude" && action==="save" && !model) {
        const code=$("claude-code").value.trim();
        if (!code) {
          const login=await api("/muse/login/claude/start",{},15000);
          if (!login.ok) throw Error("Claude sign-in did not start.");
          message.textContent="Finish signing in in your browser, paste the code here, then Connect again.";
          busy=false; controls.forEach(x=>x.disabled=false); return;
        }
        await api("/muse/login/claude/complete",{code},30000);
        $("claude-code").value="";
      }
      if (provider==="chatgpt" && action==="save" && !model && !$("connect-service").dataset.reuse) {
        const login = await api("/muse/login/chatgpt/start",{},15000);
        if (!login.ok) throw Error("Browser sign-in did not start. Please try again.");
        message.textContent="Finish signing in in your browser. This window will update automatically.";
        await api("/muse/login/chatgpt/wait",{},365000);
      }
      const result=await nativeModel({action,provider,model,
        key:action==="save"&&!model?$("set-api-key").value.trim():"",
        baseUrl:action==="list"||model?settings.baseUrl:$("set-base-url").value.trim()});
      if(action==="list"){
        $("choose-model").replaceChildren(...result.choices.map(x=>new Option(x.name||x.id,x.id,false,x.id===settings.model)));
        message.textContent="";
      } else {
        busy=false;
        applyProfile(result);
        message.textContent="Saved. Your next task will use "+PROVIDERS[provider].label+".";
      }
    } catch(err) {
      if (provider==="chatgpt") {
        delete $("connect-service").dataset.reuse;
        $("connect-service").textContent="Sign in with ChatGPT";
      }
      message.textContent=err.message||String(err);
      $("choose-model").value=settings.model;
    } finally {
      busy=false;controls.forEach(x=>x.disabled=false);
    }
  };
  $("connect-service").onclick=()=>request("save");
  $("model-advanced").ontoggle=e=>{if(e.target.open)request("list");};
  $("choose-model").onchange=e=>request("save",e.target.value);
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

    ["set-stt", "stt"], ["set-stt-lang", "sttLang"],
    ["set-pointer", "pointer"], ["set-exclude", "excludeApps"],
  ];
  for (const [id, key] of map) {
    const el = $(id); el.value = settings[key] ?? "";
    el.addEventListener("change", () => {
      settings[key] = el.value; saveSettings();

    });
  }
  const checks = [
    ["set-live-speak", "liveSpeak"], ["set-spoken", "spoken"], 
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
  bindPicker();
  $("rerun-onboarding").onclick = openModels;
  $("preview-confirm").onclick = () => showConfirm("Press Search in the target app?");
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
function showConfirm(text, onAnswer, seconds = 30) {
  const pill = $("confirm-pill");
  $("confirm-text").textContent = text + "  (say yes or no)";
  $("confirm-now").textContent = "Allow";
  closeExtras();$("turn-message").hidden=true;pill.classList.remove("hidden");sizeBar();
  // Surface to front + Windows toast even if window was hidden/minimized.
  shell("attention",{pairing:/Muse|pair/i.test(text)});
  setCompanion("paused");
  let left = Math.max(1, Math.floor(seconds));
  const ring = () => {
    $("confirm-count").textContent = left;
    $("confirm-in").textContent = "in " + left + " s";
    const arc = $("confirm-ring-arc");
    if (arc) arc.style.strokeDashoffset = String(97.4 * (1 - left / 30));
  };
  ring();
  clearInterval(confirmTimer);
  let answered = false;
  const finish = (ok) => {
    if(answered) return; answered = true;
    clearInterval(confirmTimer);
    pill.classList.add("hidden");sizeBar();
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
  rows.push([allowed.includes("drive"), "Desktop control", "Requires your permission"]);
  const p = PROVIDERS[settings.provider] || PROVIDERS.muse;
  rows.push([settings.provider === "muse" || settings.provider === "demo" ||
      settings.provider === "chatgpt" || !!settings.model,
    "Planner: " + p.label + (settings.model ? " · " + settings.model : ""),
    settings.model ? "" : "fetch and pick a model, or use Muse planner"]);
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
      || "check the Doctor pane"]);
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
  if (!btn) return;
  btn.title = "Talk: click to start Live voice";
  btn.onclick = () => {
    logLine("ptt mic clicked");
    btn.classList.add("recording"); setCompanion("listening");
    if (session) { endControl(); btn.classList.remove("recording"); return; }
    showView("popover"); requestLive();
    setTimeout(() => btn.classList.remove("recording"), 4000);
  };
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
  who.textContent = { user: "You", agent: "Nimbus", tool: "Action",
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
  const p = LIVE_PROVIDERS[settings.liveProvider] || LIVE_PROVIDERS.muse;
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
  logLine("live toggle on");
  // Local voice is the real path: NimbusVoice helper via agent.
  live.on = true; setLiveState("connecting");
  showView("popover"); requestLive();
  return;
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
window.__nimbusLive = { handleLiveEvent, setLiveState, liveFeed };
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
  $("live-api-key").disabled = !LIVE_PROVIDERS[settings.liveProvider]?.key;
  setLiveState("off");
}

// ---- init ----------------------------------------------------------------
function showView(name) {
  closeExtras();
  document.body.classList.toggle("sheet-open",name!=="popover");
  sizeBar();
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
  $("settings-nav").hidden = false;
  if (name === "doctor") runDoctor();
}
function init() {
  document.querySelectorAll("#tabs button").forEach((b) => {
    b.onclick = () => showView(b.dataset.view);
  });
  document.querySelectorAll("[data-goto]").forEach((b) => {
    b.onclick = () => showView(b.dataset.goto);
  });
  $("open-muse").onclick = openModels;
  $("open-settings").onclick = () => {showView("settings");showPane("general");};
  document.querySelectorAll("#settings-nav button").forEach((b) => {
    b.onclick = () => b.dataset.pane==="models" ? openModels() : showPane(b.dataset.pane);
  });
  $("quit-btn").onclick = async () => {
    await stopAll();
    try { window.close(); } catch { /* browser console */ }
    toast("Stopped. Close the window to quit.");
  };
  $("private-app").value = settings.privateApp;
  $("private-app").onchange = (e) => {
    settings.privateApp = e.target.value.trim(); saveSettings();
  };
  $("global-stop").onclick = stopAll;
  $("clear-log").onclick = () => $("task-log").textContent = "";
  document.querySelectorAll("[data-ink]").forEach((b) =>
    b.onclick = () => drawInk(b.dataset.ink));
  buildCompanionStates();

  // Sign in with Muse: code/state from relay-status via muse_agent.
  async function refreshMuseSignIn() {
    try {
      const st = await api("/muse/relay-status", null, 3500);
      const conn = st.connected_to_muse;
      if (conn && !$("muse-signin-waiting").classList.contains("hidden")) toast("Muse paired");
      $("muse-copy-code").disabled=!st.connected || !st.login_code;
      $("muse-signin-connected").classList.toggle("hidden", !conn);
      $("muse-signin-waiting").classList.toggle("hidden", !!conn);
      $("muse-connect").classList.toggle("hidden", !!conn);
      if (conn) {
        $("muse-connected-detail").textContent =
          `Scopes: ${(conn.scopes || []).join(", ")} · expires ` +
          new Date(conn.expires_at * 1000).toLocaleTimeString();
        $("muse-signin-status").textContent = st.session ? "Connected" : "Paired. Ask Muse to reconnect.";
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
    try {await api("/muse/relay-command", {action:"new_code"});} catch {toast("Could not request a code.");return;}
    toast("New login code requested");
    setTimeout(refreshMuseSignIn, 1500);
  };
  $("muse-revoke").onclick = async () => {
    try { await api("/muse/relay-command", { action: "revoke" }); toast("Revocation requested"); }
    catch { toast("Could not revoke. Press Esc twice."); }
    setTimeout(refreshMuseSignIn, 1500);
  };
  $("muse-copy-code").onclick = async () => {
    const code = $("muse-login-code").textContent;
    try { await navigator.clipboard.writeText(code); toast("Code copied"); }
    catch { toast(code); }
  };
  $("remote-open-models").onclick = openModels;
  $("history-clear").onclick = () => { history = []; saveHistory(); renderHistory(); };
  $("doctor-run").onclick = runDoctor;

  // Capsule first: a throw in any settings/live binder must never
  // leave the mic/gear/stop buttons dead (click = nothing happens).
  for (const bind of [bindControl, bindPTT, bindSettings, bindLive, bindMicTest]) {
    try { bind(); } catch (e) { logLine("bind " + bind.name + " failed: " + (e.message || e)); }
  }

  renderMode();
  renderHistory();
  setCompanion("idle");
  autoSetup();
  refreshStatus();
  setInterval(refreshStatus, 6000);

}
init();
if(settings.liveAuto!==false && localStorage.getItem("nimbus.liveConsent")==="1"){
  callMode=true; setTimeout(()=>{ if(!session&&!starting) beginVoice(); },1200);
}

// ---- microphone test (device picker + level meter) -------------------
function bindMicTest(){
  const sel=$("mic-device"); if(!sel) return;
  sel.value=settings.micDevice||"";
  sel.onchange=()=>{settings.micDevice=sel.value;saveSettings();};
  const la=$("set-live-auto");
  if(la){la.checked=settings.liveAuto!==false;la.onchange=()=>{settings.liveAuto=la.checked;saveSettings();
    if(la.checked&&localStorage.getItem("nimbus.liveConsent")==="1"&&!session){callMode=true;beginVoice();}};}
  const snd=$("set-sounds"),vol=$("set-sound-volume");
  if(snd){snd.checked=settings.sounds!==false;snd.onchange=()=>{settings.sounds=snd.checked;saveSettings();uiSound("confirm");};}
  if(vol){vol.value=settings.soundVolume??50;vol.oninput=()=>{settings.soundVolume=+vol.value;saveSettings();};}
  // Handler first: enumerateDevices can hang in WebView2 and used to
  // leave this button with no handler at all (click = nothing).
  $("mic-test").onclick=async()=>{
    logLine("mic test clicked");
    $("mic-status").textContent="Starting microphone test…";
    const st=$("mic-status");
    if(tauriInvoke){ // test the real NimbusVoice helper, not WebView mic
      try{
        let d=await nativeModel({action:"voice_test"});
        const show=()=>{st.textContent=
          "helper: "+(d.helper_path||"NOT FOUND")+
          " | state: "+d.state+" | recognizer: "+(d.recognizer||"?")+
          (d.spawn_error?" | spawn: "+d.spawn_error:"")+
          (d.last_error?" | error: "+d.last_error:"")+
          " | log: "+d.log_file;
          if(d.stt)$("stt-status").textContent="Speech model: "+d.stt.engine+
            (d.stt.ready?" ready (offline)":" "+(d.stt.status||"")+" "+
            Math.round((d.stt.progress||0)*100)+"% of "+d.stt.model_mb+" MB"+
            (d.stt.error?" error: "+d.stt.error:""));};
        show();
        const t0=Date.now();
        const tick=async()=>{ try{d=await nativeModel({action:"voice_diag"});}catch{}
          $("mic-level").value=Math.min(100,d.level||0); show();
          if(Date.now()-t0<12000) setTimeout(tick,400);
          else {$("mic-level").value=0;
            st.textContent+=" | done: no level = wrong device or Windows mic privacy off for desktop apps.";} };
        tick(); return;
      }catch(e){ st.textContent="Voice helper test failed: "+(e.message||e); return; }
    }
    try{
      const stream=await navigator.mediaDevices.getUserMedia({audio:
        sel.value?{deviceId:{exact:sel.value}}:true});
      st.textContent="Listening, speak now. Level should move.";
      const ctx=new AudioContext(), an=ctx.createAnalyser();
      ctx.createMediaStreamSource(stream).connect(an);
      const buf=new Uint8Array(an.frequencyBinCount), t0=Date.now();
      const tick=()=>{ an.getByteTimeDomainData(buf);
        const peak=Math.max(...buf.map(v=>Math.abs(v-128)))/128;
        $("mic-level").value=Math.round(peak*100);
        if(Date.now()-t0<8000) requestAnimationFrame(tick);
        else { stream.getTracks().forEach(t=>t.stop()); ctx.close();
          $("mic-level").value=0; st.textContent="Mic test done. No movement means wrong device or Windows mic privacy is off."; } };
      tick();
      const devs=await navigator.mediaDevices.enumerateDevices();
      const cur=sel.value; sel.length=1;
      for(const d of devs.filter(d=>d.kind==="audioinput"&&d.deviceId))
        sel.appendChild(new Option(d.label||"Microphone",d.deviceId));
      sel.value=cur;
    }catch(e){
      st.textContent="Microphone blocked: "+e.name+". Windows Settings > Privacy > Microphone: allow desktop apps, then retry.";
    }
  };
  Promise.race([navigator.mediaDevices?.enumerateDevices() || [],
    new Promise(r => setTimeout(() => r([]), 2500))]).then(devs => {
    for(const d of (devs||[]).filter(d=>d.kind==="audioinput"&&d.deviceId))
      sel.appendChild(new Option(d.label||"Microphone",d.deviceId));
    sel.value=settings.micDevice||"";
  }).catch(()=>{});
}
