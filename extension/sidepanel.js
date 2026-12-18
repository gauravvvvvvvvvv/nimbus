// Freefall side panel. Talks only to the local agent on 127.0.0.1:8795.
// This page is the bridge surface Muse drives in Chrome: status, pairing
// approval, task box, planner inbox (frame + command-lines reply), stop.
const AGENT = "http://127.0.0.1:8795";
const $ = (id) => document.getElementById(id);

const MODE_NOTES = {
  "dry-run": "Plans and shows every step. Nothing is clicked.",
  background: "Acts in your apps while you keep working. Your pointer stays put.",
  drive: "Moves your real pointer and keyboard. You watch it work.",
  guide: "Draws on your screen and talks you through it. Never acts.",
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

// Pick up anything the service worker cached, then poll live.
if (typeof chrome !== "undefined" && chrome.storage) {
  chrome.storage.session.get(["plannerRequest"]).then((v) => {
    if (v.plannerRequest) showPlanner(v.plannerRequest);
  }).catch(() => {});
}
refresh();
pollNext();
setInterval(refresh, 3000);
setInterval(pollNext, 5000);
