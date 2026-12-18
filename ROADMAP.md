# Freefall for Windows — Roadmap

Date: 17 December 2026
Upstream: https://github.com/walidboulanouar/freefall (MIT, v0.3.0, commit 8fc22dd)
Target: full macOS feature parity on Windows, plus a browser console so Muse
(or any agent/human with permission) can access the Windows machine from a
browser with nothing installed on the browser side.

## What already exists upstream (do not rebuild)

Freefall is one Python "brain" (planner model, decision model, safety gate,
providers, MCP server) plus one client per OS speaking one WebSocket protocol
(`protocol/freefall-protocol.v1.json`, loopback `ws://127.0.0.1:8765/v1/session`).

The Windows client (`clients/windows`, Rust, shared `clients/core`) already has:

- Full-screen capture via Windows.Graphics.Capture + D3D11 readback + JPEG,
  and Private mode (one bound app instance, pid + process start time,
  composited on black, fail-closed).
- UI Automation accessibility tree for the bound app, password fields never
  read or acted on by element.
- Background acting without moving the pointer (Invoke/Toggle/Selection/
  ExpandCollapse/Value patterns, SetFocus, posted messages).
- Drive acting via SendInput (tagged events, paced typing, modifier guard,
  takeover detection), low-level hooks for Esc-twice stop.
- Dry-run (default), Background and Guide modes; consent disclosure before
  the first frame; owner-token HMAC handshake with the brain it starts.
- MSI packaging with the bundled Python brain, Start menu entry, PATH entry.
- CI: Rust tests, Clippy, a real Windows desktop e2e against a fixture app,
  MSI install/uninstall checks.

## What is missing vs the macOS app (the actual work)

1. **No GUI at all.** Headless binary + a cmd launcher that runs dry-run tasks.
   No tray app, popover, onboarding, settings, history, or update flow.
2. **Drive mode is refused** by the headless binary because there is no
   consent UI. The SendInput code exists and is tested with fakes/CI, but has
   not run on a real desktop.
3. **No voice in the Windows client.** No push-to-talk shortcut, no mic
   capture, no spoken replies. (The brain supports STT/TTS providers and
   local speech models; the client does not feed it audio.)
4. **No companion overlay, no Guide drawing.** Protocol `x-draw` is marked
   TODO for Windows/Linux; the client does not send the `draw` capability.
   No confirmation pill UI — a client without UI denies every confirm request,
   so send/delete/pay/credential actions can never be approved.
5. **No key storage UI.** Keys come from shell environment variables only.
   macOS uses Keychain; Windows equivalent is Credential Manager.
6. **Single monitor.** Full-screen capture is the primary monitor only;
   Private mode binds to the monitor chosen at session start.
7. **No Live mode UI, no routines UI, no per-app notes UI, no doctor/
   readiness surface, no app picker for Private mode** (CLI `--private APP`
   with executable names only).
8. **Unsigned MSI**, no auto-update, limited real-machine testing.

## Product shape

### 1. Windows app
- **Shell: Tauri 2** around the existing Rust core as a library. Reasons:
  the core is already Rust; WebView2 ships with Windows 11 (evergreen on 10);
  and the same TypeScript frontend becomes the browser console (below), so
  desktop UI and web UI are one codebase, not two.
- System tray app + popover (ask box, mode picker, status), onboarding
  (disclosure, model pick, key entry, dry-run first), Settings (models,
  voice, safety, shortcuts, privacy), History.
- Keys in **Windows Credential Manager**, handed only to the brain process
  the app starts, as environment — same rule as macOS Keychain.
- **Companion overlay**: transparent, always-on-top, click-through window
  showing state (idle/listening/thinking/working/paused/error/done), flying
  to targets, Guide ink (point/circle/arrow/highlight), confirmation pill.
- **Push-to-talk**: global shortcut (default Ctrl+Space, configurable),
  WASAPI mic capture, partial transcripts, instant commands stay instant.
- **Spoken replies** via Windows speech synthesis, OpenAI voice optional.
- Brain stays the bundled Python brain for now. Upstream is porting the
  brain to Rust in slices (`clients/brain/`); we track that, not fork it.

### 2. Browser access for Muse (the new part)
Reality check: a browser tab alone cannot click native Windows apps or
capture the whole screen persistently — OS/browser sandboxing forbids it.
So "no install" applies to the Muse side: Muse opens a URL in its browser
and gets a console. The Windows side runs the small tray agent above.

- **Outbound-only connection.** The Windows agent dials out over WSS to a
  relay; no inbound ports, no port forwarding, works behind NAT.
- **Pairing + approval.** Agent shows a pairing code/QR. Each browser
  session needs approval in the Windows app (or a pre-approved device),
  with a scope: observe-only / dry-run / background / drive, optional
  single-app Private scope, and an expiry. Kill switch in tray + console.
- **Transport.** WebRTC (video + data channel, DTLS-SRTP end-to-end) for
  the live screen and commands; signaling through the relay. Fallback:
  JPEG frames + JSON over the existing protocol through the relay.
  The relay never stores frames and cannot read the session.
- **Console** = the same frontend as the desktop app, hosted as a static
  site: live screen, task box, mode switch, task list, stop button,
  confirmation prompts. Risky confirmations (send/delete/pay/credentials)
  are approved by Gaurav, not by the browser session alone.
- **Remote MCP** as the programmatic twin: `observe / run_task / act /
  stop / set_mode` over HTTPS with a bearer token, same scopes and audit
  log, for agents that are not driving a browser.
- Model keys never leave the Windows machine. Audit log of every remote
  session and action stays local.

## Reprioritised 17 December 2026: remote control is the product

Gaurav's core requirement, restated: he commands Muse from wherever he is
(browser, phone, this chat), and Muse controls his laptop through Freefall.
So the browser console + relay move ahead of the parity shell:

1. Laptop agent running (existing headless client + brain, then our shell).
2. Relay bridge + browser console: Muse opens a URL, pairs with approval,
   sees the live screen, sends tasks / act commands, reads results.
   Muse can be the planner herself (observe + act through the safety gate),
   so no second model key is needed for that loop; run-task mode uses the
   brain's configured model when one is set.
3. Scopes and confirmations: observe / dry-run / background / drive,
   risky steps approved by Gaurav on phone or laptop, kill switch, audit.
4. Only then the full parity shell (tray, voice, overlay, settings).

Private fast path already available: Gaurav's laptop and Muse's VM were
put on his Tailscale on 9 December 2026, so a tailnet-only console can be
tested without a public relay. Public relay (outbound WSS, pairing) is the
shippable version for phone/browser with nothing installed. SSH into the
laptop stays off unless he explicitly asks; control goes through Freefall.

## Phases

### Phase 0 — Fork, audit, prove the loop (first)
- Fork upstream to `gauravvvvvvvvvv/freefall`; branches per feature
  (`feat/windows-shell`, `feat/web-relay`, ...), upstream kept as remote so
  fixes can go back as PRs in slices.
- Parity matrix: every macOS feature × Windows state (done / partial /
  missing), from the README, protocol spec and client code.
- Run upstream test suites; install the preview MSI on Gaurav's laptop
  (i5-11320H, 16 GB, no GPU — cloud model default, local models optional)
  and prove dry-run + background against Notepad and the fixture app.
- Exit criteria: a real task planned and dry-run on his machine, gaps list
  confirmed by use, not just by reading.

### Phase 1 — Windows shell MVP
- Tauri tray app + popover + onboarding + settings + Credential Manager.
- Mode picker with **Drive unlocked behind its consent flow**; confirmation
  pill so risky actions can be approved; doctor/readiness screen.
- Text ask first, then push-to-talk voice.
- Exit criteria: install MSI, pick model, hold shortcut, say a task,
  watch it act in Background and Drive, Esc twice stops it.

### Phase 2 — Browser console for Muse (observe → dry-run → act)
- Relay + pairing + scopes + audit; static console; WebRTC screen.
- Milestone A: Muse opens the URL, pairs with approval, sees the screen,
  sends a dry-run task, reads the plan.
- Milestone B: Background acting from the browser in Private (one-app)
  scope. Milestone C: Drive with per-action confirmations to Gaurav.
- Exit criteria: Muse completes a real task on the Windows machine from
  its own browser, Gaurav approves the risky step, log shows everything.

### Phase 3 — Parity polish
- Companion overlay + Guide drawing (`draw` capability), Private app
  picker, multi-monitor capture and target switching, open app/folder/
  URL/mailto via ShellExecute + Start-menu search, exclude-app masking.
- Live mode, routines, per-app notes, history, spoken replies, local
  STT (whisper/parakeet ONNX on Windows), instant-command verification.
- Latency benchmarks (six clocks, replay) on Windows; fix the slow parts.

### Phase 4 — Ship quality
- Code signing, auto-update, crash reporting (opt-in), docs, website,
  remote MCP hardening, upstream PRs for everything generic.
- Exit criteria: a stranger can install it, pair a browser, and it feels
  like the macOS app — plus the browser access macOS does not have.

## Models: any key, any login, or Muse (set 17 December 2026)

Nothing is tied to OpenRouter or any single vendor. The planner can be:

- **Muse herself, no key** — brain points at the local planner agent;
  frames go to Muse, command lines come back through the safety gate.
- **Any API key** — OpenAI, Anthropic, Gemini, DeepSeek, OpenRouter as
  one option among many, or a custom OpenAI-compatible endpoint. The app
  fetches that provider's model list with the key, filters to vision
  models, and lets the user pick. Keys live in Windows Credential
  Manager and go only to that provider.
- **Browser login** — official flows only (ChatGPT plan via Codex login
  as upstream does, provider OAuth where offered). No cookie scraping.
- **Local models** — Ollama, LM Studio, vLLM, fetched from the local
  server's model list.
- **Demo** — scripted, offline, dry-run, for first-run proof.

Default first run needs no key: Muse planner or Demo. A provider is
only ever chosen by the user, never assumed.

## Rules we keep from upstream
- Dry-run default. Guide never acts. Esc twice stops everything.
- Password values never read, never sent, never drawn over.
- Disclosure before the first frame; name every hosted service that gets
  screen/voice/text. No telemetry.
- Confirm before send/delete/pay/credentials/quit/close; no answer = no.
- Protocol changes go in the schema first, with tests on every client.
