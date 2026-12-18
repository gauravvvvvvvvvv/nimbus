# Nimbus

Talk to your AI, it acts on your PC. Nimbus is a Windows voice-control
app with its own design: a colored orb on top, plain status text below
it, no icon clutter. Call Muse from the app, sign in with ChatGPT or
Claude, use any API key, or run a local model. Offline speech
recognition is built in as a fallback.

Inspired by [Freefall](https://github.com/walidboulanouar/freefall).
Nimbus is its own product and design; portions derived from Freefall
keep their MIT notice in [LICENSE](LICENSE).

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
- **Minimal UI** — orb on top, status text below it (Idle, Listening,
  Thinking, Running, Waiting, Done), plain text actions, macOS-style
  colored frosted glass. Settings are only Models, Voice, Safety,
  History, Doctor, About. No junk options.
- **Any AI** — in-app: Muse pairing, ChatGPT sign-in, Claude sign-in,
  any API key, local models. Over the relay: any agent that can run a
  WebSocket client can pair with a code and drive Nimbus the way Muse
  does. A plain ChatGPT chat cannot hold a relay connection by itself;
  use the in-app ChatGPT sign-in, or an MCP/HTTP bridge (planned) so
  ChatGPT and other tool-using AIs can call Nimbus as tools.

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

MIT. See [LICENSE](LICENSE). Nimbus is inspired by Freefall; portions
derived from the MIT-licensed Freefall project retain their original
copyright notice there. Anyone can use Nimbus with any AI above.
