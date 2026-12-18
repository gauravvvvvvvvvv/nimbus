# Freefall Windows shell

Tauri 2 shell around the existing Rust client core. One frontend serves
the desktop popover and the browser remote console. To build on Windows:

    npm install
    npm run tauri dev

Frontend (`index.html`, `src/main.js`, `src/style.css`, vanilla JS, no CDN)
mirrors the macOS app exactly (upstream `app/Sources/FreefallApp` +
`Theme.swift` tokens, reference screenshots in `upstream/assets/`):
light popover by default (dark via Settings > General > Appearance or
system), orange Drop logo, header with status dot ("Waiting for you" /
"Ready" / "Working") and gear, ask field with orange mic circle and
^Space keycap, "Hold ^Space to talk from any app" + Instant hint, Live
toggle row (always-on voice+screen, barge-in interrupt, transcript feed,
timer/cost; Live model picker in Settings > Voice), Dry-run / Background /
Drive / Guide segments with the Mac mode notes, Now task card with timer,
Stop pill and step checklist (orange checks, amber waiting ring, timings),
Recent list, History / Settings / Quit footer. Settings uses the Mac panes
(General, Voice, Models, Safety, Shortcuts, Privacy, About) with Remote
console and Doctor tucked in as extra panes. Onboarding is six steps with
the sky-gradient header, floating provider pills, step dashes and orange
Continue. Confirmation is the white pill with amber countdown ring,
Cancel / Now. Companion is the orange teardrop Drop with mac states
(idle/listening rings/thinking shimmer/working/paused amber/error pink/
done check) and dark status pill. Upstream logo assets live in
`src/assets/`.

Model selection is provider-agnostic, nothing assumed: Muse as planner
(no key, default), Demo, ChatGPT plan via official Codex browser login,
API keys for OpenAI / Anthropic / Gemini / DeepSeek / OpenRouter / custom
OpenAI-compatible base URL, and local Ollama / LM Studio / vLLM. Fetch
models lists that provider's models with vision/tools/context badges and
search. Keys are never persisted in the browser; the shell stores them in
Windows Credential Manager and hands them only to the brain it starts.

Wired to `relay-prototype/muse_agent.py`: `GET /muse/status`,
`POST /muse/task`, `POST /muse/stop`, `GET /muse/next`,
`POST /muse/reply`, with graceful offline state. Settings/history persist
in localStorage for the prototype.

Zero manual setup (see ../packaging/ZERO-SETUP.md): installer ships
shell+brain+client+planner agent, creates the private-profile firewall
rule, Start Menu shortcut and autostart-to-tray. On first run and every
launch the shell writes config itself (Muse planner no-key default),
starts brain+agent as hidden sidecars, stores keys in Credential
Manager, and shows pairing approval as an in-app pill. Rust commands:
setup_first_run, write_config, agent_start/stop/status, brain_start/stop,
pairing_pending/decide, doctor_run (auto-fix), store_key/key_present/
delete_key. Frontend calls autoSetup() on load and polls pairing.

Stub / unbuilt still: agent pairing endpoints
(/muse/pairing-pending, /muse/pairing-decision) do not exist in
muse_agent.py yet, shell surfaces the error and never fakes approval;
Tauri Windows build untested (tray, autostart, Credential Manager,
WASAPI mic probe, capture probe); agent live endpoint + WASAPI
streaming/playback; confirmation endpoint from brain; auto-update.
