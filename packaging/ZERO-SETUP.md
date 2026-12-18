# Zero manual setup: every manual step and its replacement

Rule (Gaurav, 17 December 2026): we should not have to do anything
manually, the exe should do it all. The product flow is: run the
installer, open Freefall, pick a planner (or accept Muse, no key),
approve pairing in the app when asked. Everything below that used to
be a human step is now owned by the installer or the shell.

| Manual step today (prototype) | Automated replacement | Where |
|---|---|---|
| Download MSI + SHA256SUMS, verify hash | One installer; update manifest verifies hash/signature in-app. Hash file stays for the cautious, never required | packaging/DESIGN.md §3 |
| Save `muse_agent.py` somewhere | Agent ships in MSI at `agent\muse_agent.py`, started hidden by shell with bundled Python | `zero-setup.wxs`, `agent_start` |
| Edit `%USERPROFILE%\.config\freefall\config.toml` | Shell `write_config` merges provider/decider/base_urls, preserves other lines, atomic rename; default Muse planner no-key | `main.rs: write_config`, `setup_first_run` |
| Close old brain/Freefall windows | Shell supervises brain+agent as sidecars, one instance each, killed on quit, restarted by doctor auto-fix | `brain_start/agent_start`, `doctor_run` |
| Run agent in a terminal, leave it open | `CREATE_NO_WINDOW` sidecar, tray app, autostart at logon | `spawn_hidden`, WiX autostart |
| Windows Firewall prompt, allow Private | Installer creates private-profile, local-subnet, program-scoped rule for port 8795; public stays closed, no prompt | `zero-setup.wxs` FirewallException |
| Approve session with `y` in terminal | In-app pairing pill: who, scopes, fingerprint, Approve/Deny, expiry; agent endpoint `POST /muse/pairing-decision` | shell `pairing_decide`, main.js pill poll |
| Restart agent with `FREEFALL_ALLOWED_MODES=...` for acting modes | Scope toggles in Settings/onboarding; shell restarts sidecar with new env; drive still needs explicit consent toggle | `agent_start(allowed_modes)` |
| Paste API key into env vars | Key field in onboarding/settings -> Credential Manager `Freefall/<vendor>`; brain gets only that vendor's key in env | `store_key/key_present` |
| Fetch/pick models by hand | Provider picker fetches models with the key, vision-filtered, click to select; config written by shell | shell onboarding/settings |
| ChatGPT login via CLI | Sign-in button runs official Codex browser login from shell | onboarding (stub until shell build) |
| Check mic/display/permissions manually | Doctor checks with auto-fix (restart sidecars, rewrite config) and exact Windows setting named when user action is truly required (mic privacy) | `doctor_run`, Doctor tab |
| Tell Muse "it is running" | Agent status polled by shell; pairing request appears as pill; remote console pairs through relay approval | shell status + pairing pill |
| Uninstall cleanup by hand | MSI removes payload, shortcuts, autostart, firewall rule; user data survives by design, in-app Remove my data | DESIGN.md §4 |

## First-run sequence (what the user sees)

1. Installer finishes, Freefall opens (or tray icon appears at logon).
2. Shell self-setup runs before onboarding: config written (Muse
   planner default), data dirs created, agent + brain started hidden.
3. Onboarding: disclosure -> planner pick (Muse no-key preselected,
   any key/login/local alternatives) -> permissions explained with
   doctor results -> dry-run proof. No terminal, no file editing.
4. When Muse/a console requests pairing, a pill appears in-app with
   scopes; Approve or Deny. Nothing acts before approval.
5. Live/task use. Esc twice stops. Updates offered in-app, verified,
   installed on click.

## Honest gaps

- Agent endpoints `/muse/pairing-pending` and
  `/muse/pairing-decision` do not exist in `muse_agent.py` yet; shell
  commands call them and surface errors, they do not fake approval.
  Terminal `input()` approval must be removed when they land.
- Shell Rust is written, not built: Tauri build on Windows still owed
  (tray, autostart plugin, Credential Manager, WASAPI mic probe,
  Graphics Capture probe in doctor).
- WiX fragment needs inclusion in upstream `Freefall.wxs` build and
  install/uninstall CI check on Windows; firewall extension package
  must be added to the build.
- Mic privacy permission is the one thing Windows reserves for the
  user; doctor deep-links the exact Settings page instead of asking
  the user to hunt.
