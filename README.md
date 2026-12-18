# Nimbus

Talk to Muse, it acts on your PC. Nimbus is a Windows voice-control app:
call Muse from the app, speak, and Muse replies aloud and can operate
your computer with your approval. Offline speech recognition is built in
as a fallback.

## Features

- **Call Muse** — mic audio goes over your paired, end-to-end encrypted
  relay session to Muse; replies are spoken in the app and tasks run on
  your laptop. Utterance-based (speak, pause, reply), not realtime duplex.
- **Models** — sign in with Muse (pairing code), ChatGPT, or Claude, or
  use an API key / local model. Keys live in Windows Credential Manager.
- **Offline voice fallback** — whisper.cpp `small.en` (190 MB, downloaded
  once on first use, hash-checked) transcribes on this PC. No audio leaves
  the machine in local mode.
- **Safety** — dry-run by default, confirmation pill (voice yes/no or
  click) before sending, deleting, paying, credentials, quitting.
  Esc twice stops everything. Password values are never read or sent.
  No telemetry. In-app notifications only.
- **Minimal UI** — compact capsule + orb companion, macOS/iOS-style
  settings: Models, Voice, Safety, History, Doctor, About.

## Install

Download the release, run the installer. First launch: pick your
assistant in Models. For Muse, copy the login code into your Muse
chat and approve the request in Nimbus. Then open the orb menu →
**Call Muse**.

## Architecture

- `shell/` — Tauri app (capsule, orb, settings, call UI).
- `relay-prototype/` — local agent, relay agent, Muse console,
  local STT (`stt_local.py`), voice capture (`live_local.py`).
- `voice/` — Windows mic/TTS helper (`NimbusVoice.cs`).
- Relay: Cloudflare Worker + Durable Object
  (`relay-prototype/cloudflare/`), E2E-encrypted payloads, scoped
  expiring session tokens, pairing approval in-app.

## Development

```powershell
git pull
cd shell; npm ci; npm run build
cd src-tauri; cargo build --release --features tauri/custom-protocol
cd ..\..; python assemble.py
```

Kill a running Nimbus before `assemble.py` (locked DLLs). Tests:

```powershell
cd relay-prototype
python test_voice_call.py
python test_signin.py
python test_pairing.py
```

## License

MIT. See [LICENSE](LICENSE). Portions derived from the MIT-licensed
Freefall project retain their original copyright notice there.
