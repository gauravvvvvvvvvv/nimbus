# Freefall Windows packaging, signing, update, doctor, release

Date: 17 December 2026. Status: design only. Nothing signed, installed,
or published. Builds on upstream `clients/windows/packaging/` (WiX 5 MSI,
pinned embeddable Python, hash-locked brain deps, install/uninstall CI
checks) and our Tauri shell scaffold (`shell/src-tauri/tauri.conf.json`:
product Freefall, identifier `run.freefall.windows`, main + overlay
windows, MSI target). Signing facts checked against Microsoft docs and
vendor prices, December 2026; re-check before buying anything.

## 0. Zero manual setup (rule, 17 December 2026)

The user runs the installer and opens Freefall. That is all. No saving
scripts, editing config.toml, terminal approvals, firewall prompts, or
env-var keys. Full step-by-step mapping in `ZERO-SETUP.md`; WiX
fragment in `zero-setup.wxs` (agent sidecar payload, private-profile
firewall rule created by installer, Start Menu shortcut to shell,
autostart-to-tray registry entry, clean uninstall). First run and
every launch, the shell self-heals: writes config (Muse planner
no-key default), creates data dirs, starts brain+agent hidden,
surfaces pairing/confirmations as in-app pills, doctor auto-fixes
dead sidecars and missing config.

## 1. One MSI, five payloads

Keep upstream's proven shape and add the shell. Do not switch to Tauri's
bundler as the source of truth: upstream's `build-msi.ps1` + `Freefall.wxs`
already stage files, pin Python by SHA-256, verify signer thumbprints,
hash-lock dependencies, prune unsigned launchers, strip build paths, and
run `check_msi.py` table/import checks plus a real install/uninstall
check in CI. Tauri produces the shell binary; WiX packages everything.

Install layout (per-machine, `C:\Program Files\Freefall\`, same
UpgradeCode `8CE23E8A-...` so MajorUpgrade replaces the preview cleanly):

    Freefall.exe            Tauri shell (tray, popover, onboarding,
                            settings, history, doctor, confirmations)
    bin\freefall-windows.exe  Rust client (on PATH, as today)
    bin\freefall-brain.cmd    launcher copy (as today)
    brain\python\           signed embeddable CPython (pinned, as today)
    brain\...               brain package + hash-locked deps
    agent\muse_agent.py     planner agent sidecar (shell-started, hidden)
    freefall.cmd            Start menu entry -> now launches Freefall.exe
                            (keep the console flow behind --console)
    freefall-brain.cmd
    LICENSE.txt

Changes from upstream packaging:

- **local-stt extra in the bundle.** macOS DMG ships it; Windows MSI
  currently does not. Add `onnx-asr`, `onnxruntime`, `numpy`,
  `flatbuffers`, `protobuf` (pyproject `local-stt`, Python 3.12/3.13,
  ~121 MB) to the Windows brain lock, same `--require-hashes` flow.
  Model files (parakeet ~670 MB etc.) never ship in the MSI; they
  download on demand, hash-checked, into `~/.freefall/models`.
  Installer size grows from ~30 MB to roughly 150 MB; say so on the
  download page. Alternative if size hurts: a second MSI feature
  (WiX feature level, off by default) — but a feature the user must
  re-run setup to add is worse than a bigger download. Ship it in.
- **Unsigned-wheel audit stays.** cffi, cryptography, msgpack, pillow,
  pydantic-core, pywin32, rpds-py, websockets ship unsigned compiled
  parts today; Smart App Control judges them by reputation. Signing
  our own binaries (below) does not sign these. Options, in order:
  sign every staged .exe/.dll/.pyd with our certificate (allowed for
  redistribution under their licenses; keep upstream signatures where
  they exist, never strip PSF/Microsoft signatures), or accept the
  reputation risk and document it. Signing third-party binaries with
  our identity makes us answerable for them — only sign files whose
  hash came from the pinned lock, and record that in the build log.
- **Version one number everywhere:** shell, client, brain, MSI
  ProductVersion, update manifest. Tauri config version, Cargo
  workspace version, and brain `__version__` are bumped by one release
  script that fails if they disagree.
- **check_msi.py grows:** shell exe present, local-stt modules import
  in the installed brain, Start menu target is Freefall.exe, every
  shipped binary signed by the expected publisher (once signing
  exists), no build-machine paths (existing check).
- Per-user install option later if users ask; per-machine + PATH +
  all-users Start menu is the parity default and what CI checks.

## 2. Code signing: reality for an individual in India

Checked December 2026 (Microsoft code-signing options page and vendor
list prices; sources at the end):

| Route | Cost | Eligible? | SmartScreen |
|---|---|---|---|
| Azure Artifact Signing (ex Trusted Signing) | $9.99/mo Basic, 5,000 signatures | **No.** Individuals: US/Canada only. Organizations: US, Canada, EU, UK, AU, NZ, JP, KR, SG, CH, NO, IL. India is not listed either way | Reputation builds over time |
| OV certificate (CA) | ~$129/yr cheapest list (SSL.com), Microsoft guide $150-300/yr, plus key storage: USB token (~$379 one-off) or cloud HSM/eSigner (~$180/yr tier) | Yes, worldwide, individuals included (IV/OV identity checks) | Reputation builds over time; verified publisher name shown |
| EV certificate | ~$349/yr list and up, plus token/cloud; Microsoft guide $400+/yr | Yes, but stricter business validation; aimed at registered businesses | **Same as OV since 2024.** EV no longer bypasses SmartScreen |
| Microsoft Store (MSIX) | Free; Store re-signs | Yes, worldwide | No warning for Store installs |
| SignPath Foundation (OSS) | Free for qualifying open-source projects | Possibly: MIT project, but publisher identity is SignPath Foundation and the project must meet their criteria | Reputation builds; identity is theirs, not Gaurav's |
| Unsigned (today) | $0 | n/a | Warning every release; reputation resets per file; Smart App Control may block outright |

Other hard facts: since June 2023 code-signing private keys must live
in hardware (token or cloud HSM) — no .pfx on disk. Certificates issued
from 1 March 2026 are valid at most 460 days. SmartScreen uses
publisher + file-hash reputation; a newly signed file still warns until
roughly hundreds of clean installs over several weeks. Signing buys:
verified publisher name in the prompt, reputation that carries across
releases signed with the same identity, Smart App Control eligibility,
and tamper evidence. It does not buy a warning-free day one, at any
price.

Recommendation for Gaurav (individual, India, no company assumed):

1. **Now / beta:** stay unsigned like upstream, publish SHA256SUMS with
   every release (upstream already does), and say plainly on the
   download page that Windows will warn and how to verify the hash.
   Zero cost, honest, matches upstream's current state.
2. **First paid step:** OV certificate with cloud signing (no token to
   ship to India, works from CI/laptop anywhere). Budget roughly
   $129/yr cert + ~$180/yr cloud signing tier, or token route ~$129 +
   $379 once. Publisher name will be his legal name; decide that
   consciously, it shows in every install prompt.
3. **Never EV for SmartScreen** — that reason died in 2024. EV only if
   a driver/procurement requirement appears; none exists here.
4. **Watch Azure Artifact Signing eligibility.** If India or
   individuals worldwide are added, $9.99/mo beats OV and the signing
   step is a CI action. Re-check at each release.
5. **Store/MSIX as a parallel channel** if a warning-free install ever
   matters more than the MSI: free and re-signed, but a second
   packaging format, Store review, and sandbox rules (capture, hooks,
   SendInput, PATH, bundled Python) need a feasibility spike first.
   Not parity; do not let it block the MSI.
6. SignPath Foundation is worth one application once the fork is a
   real public project, if signing under their identity is acceptable.

Signing mechanics when we get there: sign shell exe, client exe, then
MSI last (signing the MSI after WiX builds it), RFC 3161 timestamp so
signatures outlive the 460-day cert, verify with `signtool verify /pa`
in CI, and fail the release if the signer name/thumbprint differs
from the pinned expected publisher — same pattern upstream already
uses for the PSF/Microsoft Python signatures.

## 3. Auto-update

Tauri updater plugin, but pointed at our own signed manifest, and
update means replacing the whole MSI payload, not just the shell:

- Manifest: static JSON on GitHub Releases (or the project site):
  version, notes URL, MSI URL, MSI SHA-256, minisign/Ed25519 signature
  over the manifest + hash. The shell embeds the public key; a
  manifest that does not verify is ignored and logged, never offered.
- Flow: shell checks on start and daily (no telemetry; a plain GET),
  shows "update available" in tray/settings, downloads only on user
  click, verifies hash + Authenticode signer (once signed) + manifest
  signature, then runs `msiexec /i ... /passive` and relaunches.
  Never silent-install: this app can click and type; it does not
  replace itself unasked. Brain/client are never updated separately —
  one version, one MSI, MajorUpgrade.
- Rollback: keep the previous MSI cached under
  `%LOCALAPPDATA%\Freefall\updates\` (one version), "reinstall
  previous version" in Settings > About runs it with
  `REINSTALLMODE` downgrade allowed explicitly. Manifest can carry a
  `yanked` list; a yanked version stops being offered and the shell
  tells users on it to roll back. Downgrade error in WiX stays for
  manual installs; the updater passes the property that permits it.
- Channels: stable only at first. A beta channel is a second manifest
  URL behind a settings toggle, added when there are beta users.
- Update signing key custody: generated offline, private key never in
  the repo or CI secrets of the public fork until releases are
  automated; losing it means users must manually install once to get
  a new key, so back it up like a password.

## 4. Install / uninstall data handling

- Program Files payload: replaced by MajorUpgrade, removed on
  uninstall (existing check-msi.ps1 verifies folder, Start entry,
  Apps entry gone). PATH entry removed (`Permanent="no"`, existing).
- User data is **not** in Program Files and survives upgrade:
  `~/.config/freefall/config.toml`, `~/.freefall/` (history, routines,
  app notes, audit log, downloaded speech models), Credential Manager
  entries `Freefall/*` (provider keys), pairing records for remote
  consoles. Uninstall leaves all of it by default — reinstalling must
  not lose keys or models — and the uninstall finish page / Apps entry
  says where data lives and how to delete it manually.
- "Remove my data" lives in Settings > Privacy (deletes config,
  history, models, Credential Manager entries, pairings) because an
  MSI custom action running as SYSTEM must not guess which user's
  profile to wipe. If a per-user install ships later, its uninstaller
  can offer the checkbox.
- First run after upgrade: shell runs doctor (below), migrates config
  if the schema changed (brain already versions config; migration is
  additive, old keys kept), and re-asks consent only if a permission
  scope actually widened (e.g. Drive newly available).
- Logs: `%LOCALAPPDATA%\Freefall\logs\`, rotated, no screen content,
  no key material, audit log separate and append-only from the app's
  side. Crash reports opt-in only, scrubbed, parity with roadmap.

## 5. Doctor checks

Brain already has `freefall doctor` (mic query with timeout, plain-word
fixes). The shell doctor screen is the Windows surface over the same
idea plus install/remote checks; `doctor.py` here is the registry
prototype (probes injectable, fake world for tests/UI, presence-only
for secrets, every failure carries a fix, required vs optional).

| Area | Checks |
|---|---|
| System | Windows 10/11, x64, free disk (models need 0.3-1.1 GB) |
| Install | install folder, shell exe, client exe, bundled brain Python, Authenticode signer matches release publisher, update channel reachable + manifest verifies |
| Brain | listening on loopback port, owner-token HMAC handshake (verified live per session; doctor reports last result), brain version == shell version |
| Models | config parses, planner provider named, provider key **present** (env or Credential Manager target name only, value never read or shown), local model endpoint reachable if configured, Muse planner agent reachable if chosen |
| Voice | mic device present (WASAPI enumeration, no recording), mic privacy permission, local-stt extra imports, speech model files present + hash ok, TTS voice available |
| Display | monitor count/DPI, Graphics Capture available (probe frame discarded), overlay window can be created click-through |
| Remote | Tailscale installed/connected (private link), relay reachable outbound WSS, installer-created private-profile rule for agent port 8795 present (no user prompt; flag any broad/public allow), paired consoles list + expiry |
| Safety | dry-run default on, Drive consent state, confirmation policy, audit log writable |

Doctor never captures a frame for display, never records audio, never
reads a key value, and its output is safe to paste into an issue
(window titles and file paths beyond the install folder are excluded).

## 6. Release checklist

1. Versions bumped in lockstep (shell/client/brain/MSI), changelog
   written, parity matrix updated.
2. Tests: brain targeted suite, `cargo test` clients, Windows target
   check warnings-denied, shell typecheck, doctor tests.
3. Build MSI on Windows (or CI windows runner): pinned Python +
   signer-thumbprint verification, hash-locked deps incl. local-stt,
   no build paths, unsigned-binary list reviewed.
4. Sign shell, client, MSI (when cert exists); timestamp; verify.
5. `check_msi.py tables/imports`, install/uninstall check on a clean
   VM snapshot, upgrade check from previous release, rollback check.
6. Real-desktop smoke: dry-run task, background Notepad, guide draw,
   drive with consent, push-to-talk, Esc twice, Muse planner task,
   browser console pair + task. (The owed real-desktop run upstream
   also flags.)
7. SHA256SUMS + signed update manifest published with the MSI;
   manifest signature verified by the previous release's shell.
8. Release notes name hosted-service behaviour, SmartScreen warning
   expectation, installer size, and data locations. No silent
   permission widening.
9. Tag, GitHub release on the fork, upstream PR slices opened (below),
   eligibility re-check for Azure Artifact Signing.

## 7. Upstream PR slicing

Small, independently reviewable, generic first; fork-only last.

1. **local-stt in Windows MSI** (lock regen + build-msi.ps1 + import
   check). Pure parity with the DMG; easiest yes.
2. **Doctor registry checks** that are brain-side (config/provider/key
   presence) into `freefall doctor`; Windows-only probes stay in the
   shell.
3. **Guide draw overlay renderer** + `draw` capability (core parsing
   already landed upstream; renderer is the missing half).
4. **Drive consent surface** in the client (flag exists; consent UX
   belongs to the shell, but the refusal/consent contract can go up).
5. **Tauri shell** as `clients/windows/shell/` — the big one; propose
   in an issue first with the parity matrix, land behind the existing
   console entry so nothing regresses.
6. **Signing + update manifest** scripts (signtool step, manifest
   generation) — useful to upstream even if they sign with a
   different identity; keys/certs never in the PR.
7. Fork-only, not upstreamed unless asked: Muse planner provider,
   relay/browser console, pairing/scopes/audit for remote control.

## Sources (checked 17 Dec 2026)

- Microsoft, code signing options for Windows app developers:
  https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/code-signing-options
- Azure Artifact Signing eligibility/pricing summaries checked against
  Microsoft docs: https://licenseseat.com/azure-trusted-signing ,
  https://my-ssl.com/learn/azure-trusted-signing-vs-code-signing-certificate
- OV/EV list prices and 460-day limit:
  https://onesign.global/blog/industry-news/code-signing-certificate-prices-2026/ ,
  https://dawloom.com/blog/code-signing-certificate-cost/
