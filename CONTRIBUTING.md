# Contributing to Nimbus

Thanks for helping. Nimbus is a Windows voice-control app: a Tauri shell
(`shell/`), a local Python agent and relay (`relay-prototype/`), the
brain (`brain/`), model providers (`providers/`), and a Windows mic
helper (`voice/`).

## Setup (Windows)

Requirements: Rust, Node 20+, Python 3.11+, .NET Framework 4.x.

```powershell
git clone https://github.com/gauravvvvvvvvvv/nimbus
cd nimbus
cd shell; npm ci; npm run build
cd src-tauri; cargo build --release --features tauri/custom-protocol
cd ..\..
python assemble.py
```

`assemble.py` installs Python dependencies from `requirements.txt` into
`brainlib/` (gitignored) and assembles the portable app into
`Freefall/` (gitignored). Never commit build output, vendored
dependencies, logs, or generated images.

## Rules

- One orb, one small status text, icon revolvers on orb click. No
  square cards, no settings junk, no text buttons in the floating UI.
- Safety first: dry-run by default, confirm before sending, deleting,
  paying, credentials, quitting. Password values are never read or sent.
  No telemetry. In-app notifications only, no Windows toasts.
- Zero manual setup for users: the installer/app does everything.
- Screenshot-test UI changes before opening a PR. Attach before/after.
- Keep PRs small and focused. Say what you tested, on what Windows
  version, and what you did not test.

## Tests

```powershell
python -m pytest providers voice packaging relay-prototype -q
cd shell; npm run build
```

## Licence

MIT. Portions derived from Freefall keep their MIT notice in LICENSE.
