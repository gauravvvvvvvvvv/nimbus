# Freefall browser extension

The bridge between Muse and the Freefall app on this computer, with no
Tailscale, no firewall rule, and no public relay.

## Why this works

The Freefall agent (`muse_agent.py`) listens on `127.0.0.1:8795`.
Anything that can reach loopback can drive it, and the browser already
runs on the laptop. This extension's side panel talks to the agent over
loopback HTTP. Muse operates the user's Chrome through Muse in Chrome
browser tasks, so Muse can open this panel, read status and planner
frames, send tasks, and post command-line replies, all inside the
user's own browser session. Nothing inbound is opened on the laptop,
nothing leaves the machine except what Muse already sees in Chrome.

## Load it (prototype)

1. Open `chrome://extensions`, turn on Developer mode.
2. "Load unpacked", pick this `extension/` folder.
3. Open the Freefall app (it starts the agent itself).
4. Click the Freefall toolbar icon. The side panel opens.

Product route: ship in the Chrome Web Store and have the Freefall
installer offer to open the store page on first run. No manual steps
beyond one click. The zero-install route below covers users who skip it.

## How Muse drives it

1. Muse opens the side panel in the user's Chrome (browser task).
2. Panel shows connection state. First task returns `pairing_pending`
   from the agent and the panel shows "Muse wants to connect" with the
   task and requested scopes. The user clicks Approve in the panel
   (same approval the app pill shows; either surface decides).
3. Muse types the task, picks Dry-run / Background / Drive / Guide,
   clicks Send task. Modes outside the agent's allowed scopes are
   disabled in the panel and refused by the agent (403).
4. When the brain needs a plan, the planner request lands in the panel:
   task text, screen frame image, system prompt. Muse reads the frame
   and types command lines, clicks Send reply. Lines go through
   Freefall's safety gate before anything acts, same as any planner.
5. Stop button posts `/muse/stop`. Esc twice in the app also stops
   everything, independent of the browser.

## What it talks to

Agent API on `http://127.0.0.1:8795` only:

- `GET /muse/status`, `GET /muse/pairing-pending`
- `POST /muse/task {text, mode, private}` (202 until approved)
- `GET /muse/next` planner long-poll (25s), `POST /muse/reply {id, lines}`
- `POST /muse/pairing-decision {approve}`, `POST /muse/stop`

The brain websocket (`127.0.0.1:8765`) is not used by the extension;
the agent already fronts it.

## Security

- Host permission is `http://127.0.0.1:8795/*` and nothing else. CSP on
  extension pages pins `connect-src` to the same origin.
- No content scripts, no `externally_connectable`, no web-accessible
  resources: web pages cannot see, message, or reach the extension or
  the agent through it. The agent is never exposed to the web.
- Pairing approval is still required before the first task runs, in
  this panel or the app pill. Scopes are capped by the agent's
  `FREEFALL_ALLOWED_MODES`; the panel cannot widen them.
- Frames and replies stay on loopback between panel and agent. Muse
  sees what is rendered in the panel because Muse is driving that
  Chrome, which is the point, and the user approved the session.
- Known prototype gap: the agent currently binds `0.0.0.0:8795` and
  sends `Access-Control-Allow-Origin: *`. With the extension as the
  route, bind `127.0.0.1` only and drop CORS for web origins
  (extension pages with host permission do not need it). That also
  removes the firewall-rule need entirely.

## Zero-install route: agent-served /console

Same panel, no extension: the agent serves this page itself.

- Add `GET /console` to `muse_agent.py` returning `sidepanel.html`
  (with `sidepanel.css`/`sidepanel.js` inlined or served alongside),
  plus the icons. The page already only calls relative agent endpoints
  if `AGENT` is set to `""` when served from the agent origin.
- Muse opens `http://127.0.0.1:8795/console` in the user's Chrome.
  Loopback pages are a secure context, so no mixed-content issues.
- Trade-offs vs extension: a normal tab is easier for a web page to
  attempt DNS-rebinding/CSRF against, so `/console` needs a per-launch
  token in the URL fragment (shown in the app, never sent to the
  server) checked by the page and required as a header on POSTs, plus
  `Host` header validation on the agent. The extension avoids this
  class entirely because its origin is `chrome-extension://` and host
  permission is explicit.
- Recommendation: extension as the product route, `/console` as the
  fallback for browsers without the extension (Edge/Brave can load the
  same MV3 package; Firefox needs `sidebar_action` adaptation).

## Files

- `manifest.json` MV3, sidePanel + storage + alarms, loopback host only
- `background.js` service worker: status/pairing poll, planner-next
  long-poll, badge on pairing/planner, state cache in session storage
- `sidepanel.html/.css/.js` mac-popover-styled panel; polls live while
  open (MV3 workers sleep, so the open panel is the reliable path)
- `icons/` teardrop icons cropped from the upstream logo
