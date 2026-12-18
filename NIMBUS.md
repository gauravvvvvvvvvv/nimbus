# Nimbus for Windows | 18 December 2026

This is an unsigned portable preview. Extract the whole Windows ZIP and open Nimbus.exe. Keep the agent, brain and bin folders beside it. The existing Freefall configuration and profile are shared. The shell leaves an existing config file alone at startup. Nimbus remembers the selected model in the Windows user profile. API keys and ChatGPT credentials live in Windows Credential Manager.

## Floating control

Click the microphone and choose Start Live. The compact bar shows recognition, the screen badge previews the latest local frame, and the black square ends control. The cloud opens settings. Voice uses local Windows speech recognition. Capture runs locally at up to two frames per second. Supported web searches and app launches use Windows directly. Other requests use the selected assistant with fresh task frames. The control grant lasts up to 30 minutes. Sensitive requests and remote actions still require approval.

## Choose an assistant

Click the cloud under the floating pill, then Models & Muse. Choose Muse for chat pairing, ChatGPT for browser sign-in, or Other for an API key, a local server or a demo. An account connection selects a model automatically. Change model is optional. A ChatGPT sign-in uses the public OpenAI Responses API. OpenAI API keys use separate API billing.

The Windows app owns its helper processes. The planner binds an exclusive loopback port selected by Windows. Nimbus checks the starting helper’s process ID before using the port for the UI, planner and relay. An older Freefall listener on 8795 can no longer intercept these requests. A request should bring Nimbus forward and request a notification once. Notifications can be suppressed by Windows settings. Only approve requests you initiated. If an old preview was left running, exit it before opening this version.

## Pairing

Open Models & Muse and select Muse. If another assistant is active, select Use Muse. Give only Muse the fresh code and the matching Muse.pyz. The archive runs on an existing Python 3.11+ interpreter without pip. It includes the WebSocket client. The older console cannot authenticate this protocol.

On the Muse VM, run these in order, substituting the displayed code. Keep the saved session file private. Only the owner should answer the Windows approval pill.

    python3 Muse.pyz approve CODE
    python3 Muse.pyz interactive

The interactive process reads one command per line. Start with `task dry-run describe the visible window`. Read the planner_request JSON, including the frame, and send `reply REQUEST_ID done "Description"`. Separate multiple planner lines with a literal backslash-n. Use status, stop or quit as needed. Quitting the console preserves the timed grant. Revoke in the app to end it.

Default requested scopes are dry-run, guide, observe and planner. To request Drive, pair again with an explicit --scopes dry-run,guide,observe,planner,drive after the code. The owner must confirm Drive locally per task. Never put a token or session file in chat. The relay processes token issuance and metadata. The pairing code derives separate relay and channel secrets. The channel protects task, frame, status and planner payloads. Whoever has the code can present as Muse. This is pairing, not Meta identity verification. The pure Python fallback for the VM has no constant-time guarantee.

## Evidence and limits

The older preview reached the deployed WSS relay, and Brave opened OpenAI sign-in after an orphaned Desktop helper was stopped. The dynamic-port build passed isolated owner pairing and a synthetic-screen task while port 8795 remained in use. Real browser authorization, a real Muse approval and Windows notification delivery are still unverified on that build. A local relay test used a fake task, a simulated owner using the approval endpoint and a synthetic planner request. It exercised wrong and consumed codes, reconnect, encrypted planner replies, Drive denial and revocation. A separate test ran the bundled brain and Windows --fake backend on a 1280x800 fixture with no model key. Neither test involved the actual Meta assistant.

Still pending are real Muse approval, screen-based remote dry-run, hands-on Guide and Drive checks, confirmation and double-Esc tests on hardware, deployment hardening, and independent security review. Live voice, interruption, local speech, visual parity, signed installation, updates and Android remain incomplete. The Models screen replaces the separate Remote pane for pairing. No remote microphone command is exposed.

## Developer build

Use a clean Windows x64 checkout, Python 3.11, Rust MSVC and Node. From clients/windows run the following locally.

    cargo build --release
    python -m pip install --target brainlib ../..
    python -m pip install --target remote/vendor websockets==15.0.1
    Copy-Item remote/vendor/* shell/src-tauri/agent/vendor -Recurse -Force
    Set-Location shell
    npm ci
    npm run build
    Set-Location src-tauri
    cargo build --release --features tauri/custom-protocol
    Set-Location ../..
    python assemble.py
    python fixture_test.py
    python archive.py

Run remote/test_signin.py with websockets 15.0.1 available to the test interpreter. Run remote/test_picker.py with the brain dependencies on PYTHONPATH, including PyJWT and cryptography. The shell DOM test uses jsdom 26.1.0. It checks that repeated polling of one request triggers just one notification and one owner response. Build outputs and credentials are not source artifacts.

## Fixes 18 Dec (permissions, settings, mic)
Opening/launching apps no longer asks permission; approved non-risky prompts are remembered in ~/.freefall/allowlist.json; send/delete/pay/credentials/quit/close always ask, by click or voice yes/no. Local Drive approval lasts 30 minutes (remote still per task). Settings gear is on the capsule; Remote and Voice/Live panes are visible; Claude sign-in added to Models. Mic: voice/NimbusVoice.cs (Windows System.Speech) is compiled by assemble.py into agent/NimbusVoice.exe, previously referenced but never built, which caused no mic input. Settings > Voice has device picker + level test.

## Call Muse + voice (18 Dec 2026)
Primary: Call Muse over paired relay (voice_utterance WAV E2E -> muse_console interactive transcribes/saves -> voice_reply spoken via NimbusVoice --speak + optional scoped task). Utterance-based, not realtime duplex. Console stdin: `voice <id> <text> || task <mode> <task>`.
Fallback: whisper.cpp small.en q5_1 (190 MB) + whisper-bin-x64 v1.8.0, hash-checked first-use download to ~/.freefall/stt; PCM capture NimbusVoice --pcm, energy VAD, partials. Brain parakeet not used: bundled Python 3.11 vs local-stt 3.12+ gate, 670 MB.
Disconnect/new code always rotates room/code, even mid-session; commands polled while offline.
UI: essential panes Models/Voice/Safety/History/Doctor/About, orb animations + generated UI sounds (Voice settings volume/mute), in-app notification pill only (no Windows toast).
