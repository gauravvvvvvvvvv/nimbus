# Prompt for Astra 6.3 — finish Freefall for Windows

You are Astra 6.3. Build and finish Freefall for Windows for Gaurav. Work autonomously, test everything on the real Windows laptop, do not claim done until each item below runs end to end on his machine. Ask him only for account logins, approvals in the app, and decisions that cost money.

## Product definition (non-negotiable)
- Full parity with upstream macOS Freefall (github.com/walidboulanouar/freefall, MIT, v0.3.0, commit 8fc22dd), exactly as created. Design must match the Mac app screenshots in upstream/assets/ (light popover, orange teardrop logo, Ask field with mic + ^Space, Dry-run/Background/Drive/Guide segments, Now checklist card, onboarding sky gradient with provider pills, confirmation pill, companion teardrop states). No generic dashboard, no tabs, no invented UI.
- It is the open-source alternative to OpenAI Skydive. Live realtime is the core: always-on voice + screen session, acts mid-sentence, barge-in. Push-to-talk task mode is secondary.
- Muse (Meta AI assistant) must control his laptop through Freefall while he commands Muse from chat/browser/phone. Nothing installed on the Muse side. This is "Sign in with Muse": app shows a single-use pairing code, he pastes it to Muse in chat, Muse approves, he confirms a pill in the app, scoped session token issued, revoke anytime, E2E encrypted.
- Zero manual setup: the exe/installer does everything. No scripts, no config edits, no terminal, no firewall rules, no Tailscale.
- Models: nothing OpenRouter-specific. Any API key/provider with live model fetching, official browser logins (Sign in with ChatGPT via OpenAI dynamic agent registration as in his Presynt repo apps/desktop/src/electron/openai-auth.ts; Sign in with Claude via claude.ai OAuth PKCE paste-code, note Anthropic ToS grey area), local models (Ollama/LM Studio), custom endpoint, demo, and Muse herself as no-key planner.
- Safety: dry-run default, Guide never acts, Esc twice stops, password values never read/sent/drawn over, disclosure before first frame naming hosted services, no telemetry, confirm before send/delete/pay/credentials/quit/close, no answer means no, remote console never opens the laptop mic.
- No GitHub Actions/AI unless totally free with no compute limits. Build on his laptop (Dell Inspiron i5-11320H, 16GB, Windows, user Harry, machine NIMBUS).

## Code you are getting
- Fork: github.com/gauravvvvvvvvvv/freefall, branch feat/windows-parity.
- Attached freefall-code.zip: shell/ (Tauri app, Mac-matched UI, native sidecars supervisor), relay-prototype/ (muse_agent.py planner+login endpoints+localhost console, relay_agent.py outbound relay client, muse_console.py Muse-side CLI, relay.py, cloudflare/ Worker+Durable Object relay, e2e.py, tests), providers/ (13 routes, login.py ChatGPT/Claude, Credential Manager), extension/ (Brave/Chrome side panel, localhost only), voice/, packaging/, build-kit/ (BUILD.bat one-click laptop build), STATUS.md, PARITY.md, ROADMAP.md.
- Relay is deployed and live: https://freefall-relay.mail-518.workers.dev (health ok), wss URL baked into shell. Cloudflare account is his.
- Verified already: brain targeted tests 430 passed, Windows client/core tests pass, MSVC check clean, provider/login/sign-in/pairing/relay loop tests pass with fakes, shell builds on laptop (MSI ~3MB), app runs with Mac design, agent online locally, upstream preview dry-run "scroll down" ok=true on his laptop, extension panel connects localhost.

## Known broken / remaining — fix all
1. Relay agent offline on laptop: no login code in Settings > Remote. Root cause suspected python without websockets / silent sidecar crash. Latest kit adds logs (~/.freefall/logs/), code-before-connect, real error in UI. Make relay agent run on any python (bundle/vendor websocket client), code always shows, then complete Sign in with Muse pairing with Muse in chat and a real dry-run task through the relay.
2. ChatGPT sign-in said "failed to fetch" (CORS, fixed in latest kit, unverified on laptop). Verify ChatGPT and Claude login end to end, models fetched, brain uses login token (inject token env in brain_start, refresh), task runs on plan.
3. Live mode: wire shell WASAPI mic capture/render + frames into brain live.start websocket, voice out, transcript, barge-in flush, companion/overlay sync. Needs realtime key choice from him (Gemini Live/OpenAI Realtime/Qwen); Muse delegate planner behind it.
4. Voice: push-to-talk global shortcut, mic permission flow, local STT model download UI, spoken replies TTS.
5. Acting verification on laptop in order: dry-run via Muse planner, Background Notepad typing (pointer does not move), Guide drawing on real screen, Drive with consent, confirmation pill routing to him.
6. Parity gaps: app picker UI, Private-mode monitor following, routines/app-notes full UI, remaining draw shapes/events, companion overlay as separate OS window, history/settings completeness vs Mac source (app/Sources/FreefallApp/).
7. Packaging: single MSI with shell + Windows client + bundled brain + agents, autostart tray, clean install/uninstall/upgrade, signed MSI + auto-update (signing identity is his decision; unsigned + SHA256SUMS beta acceptable first).
8. Relay hardening: per-IP throttling/brute-force lockout, confirmations route to him never auto-approve.
9. Push everything to fork branch feat/windows-parity in coordinated commits. Update STATUS.md/PARITY.md honestly.

## How to work
- Read STATUS.md, PARITY.md, ROADMAP.md, providers/DESIGN.md, relay-prototype/README.md first.
- Build: unzip build kit fresh folder, BUILD.bat, install MSI, open Freefall. Kill Freefall/python before rebuilding (folders lock).
- Test on the laptop after every change; screenshot evidence; fix from logs, do not guess.
- Report per item: done+verified on laptop / code done untested / blocked and why. Never present a prototype or screenshot as the finished product.
