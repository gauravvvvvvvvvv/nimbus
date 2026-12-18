// Freefall extension service worker.
// Polls the local agent (127.0.0.1:8795 only) and caches state in
// chrome.storage.session so the side panel renders instantly and Muse,
// driving Chrome, can read a stable surface. No web page ever sees this:
// no content scripts, no externally_connectable, host permission is
// loopback-only.
const AGENT = "http://127.0.0.1:8795";

chrome.sidePanel
  .setPanelBehavior({ openPanelOnActionClick: true })
  .catch(() => {});

async function fetchJson(path, options, timeoutMs = 8000) {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(AGENT + path, { ...options, signal: ctrl.signal });
    const body = await res.json().catch(() => ({}));
    return { status: res.status, body };
  } finally {
    clearTimeout(t);
  }
}

async function pollStatus() {
  try {
    const [{ body: status }, { body: pairing }] = await Promise.all([
      fetchJson("/muse/status"),
      fetchJson("/muse/pairing-pending"),
    ]);
    await chrome.storage.session.set({
      agent: { online: true, status, pairing, at: Date.now() },
    });
    chrome.action.setBadgeText({ text: pairing.pending ? "1" : "" });
    chrome.action.setBadgeBackgroundColor({ color: "#e86a3c" });
  } catch {
    await chrome.storage.session.set({
      agent: { online: false, status: null, pairing: null, at: Date.now() },
    });
    chrome.action.setBadgeText({ text: "" });
  }
}

// Planner inbox: /muse/next long-polls up to 25s on the agent. Keep one
// request in flight while the panel is open; store the request so the
// panel (and Muse driving it) can show frame + reply box. MV3 workers
// die when idle, so this loop is best-effort: the panel also polls
// directly while open, which is the reliable path.
let nextInFlight = false;
async function pollNext() {
  if (nextInFlight) return;
  nextInFlight = true;
  try {
    const { body } = await fetchJson("/muse/next", undefined, 30000);
    if (body && body.type === "planner_request") {
      await chrome.storage.session.set({ plannerRequest: body });
      chrome.action.setBadgeText({ text: "!" });
      chrome.action.setBadgeBackgroundColor({ color: "#e86a3c" });
    }
  } catch {
    // Agent offline; status poll already reports it.
  } finally {
    nextInFlight = false;
  }
}

chrome.alarms.create("freefall-status", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener((a) => {
  if (a.name === "freefall-status") {
    pollStatus();
    pollNext();
  }
});

chrome.runtime.onInstalled.addListener(() => {
  pollStatus();
  pollNext();
});
chrome.runtime.onStartup.addListener(() => {
  pollStatus();
  pollNext();
});

// Panel asks the worker to refresh immediately after actions.
chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.type === "freefall-refresh") {
    Promise.all([pollStatus(), pollNext()]).then(() =>
      sendResponse({ ok: true })
    );
    return true;
  }
  return false;
});
