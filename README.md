<p align="center">
  <img src="docs/assets/logo.png" width="120" alt="Nimbus orb logo">
</p>

<h1 align="center">Nimbus</h1>

<p align="center">
  Talk to your AI, it acts on your PC.<br>
  A floating orb for Windows. One orb, one small status text,
  icon controls that orbit it when clicked.
</p>

<p align="center">
  <img src="docs/assets/orb-closed.png" width="220" alt="Nimbus orb, closed">
  <img src="docs/assets/orb.png" width="220" alt="Nimbus orb with icon controls open">
</p>

## What it does

- **Any AI** — sign in with ChatGPT or Claude, use an API key, or run a
  local model. Keys live in Windows Credential Manager, never in config
  files.
- **Live voice control** — always-on listening after one consent,
  offline speech recognition fallback (whisper.cpp, downloaded once,
  hash-checked). No audio leaves the machine in local mode.
- **Safety first** — dry-run by default, confirmation before sending,
  deleting, paying, credentials, or quitting (voice yes/no or click).
  Esc twice stops everything. Password values are never read or sent.
  No telemetry. In-app notifications only.
- **Minimal UI** — a living colored orb whose inside moves with its
  state (idle, listening, thinking, working, speaking, waiting, approval,
  denial, done, error), a small
  adaptive status text under it, and mic / settings / stop icons on a
  fixed orbit, shown only when you click the orb. Settings are only
  Models, Voice, Safety, Doctor, About.

## Install

Download the latest release, run the installer. First launch: open
Settings → Models and pick your assistant.

## Architecture

| Path | What |
| --- | --- |
| `shell/` | Tauri app: orb UI and settings |
| `agent/` | Local agent, desktop control, speech recognition, voice capture |
| `brain/` | Planner brain (providers, safety gate, screen frames) |
| `providers/` | Model provider registry, sign-in flows, model fetching |
| `voice/` | Windows mic/TTS helper |
| `packaging/` | Installer |

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md). Short version (Windows):

```powershell
cd shell; npm ci; npm run build
cd src-tauri; cargo build --release --features tauri/custom-protocol
cd ..\..
python assemble.py
```

## Status

Early preview. Windows only. Unsigned builds may trigger SmartScreen.
Known gaps: signed installer and auto-update.

## Licence

MIT. See [LICENSE](LICENSE).
