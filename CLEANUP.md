# Nimbus cleanup (approved theme, 18 Dec 2026)

Approved design: orb on top, status text below it showing what is
happening and whether a command is running, plain text actions, no
settings/mic/stop icons, macOS-style colored frosted glass.
Orb phases: Idle calm, Listening rings, Thinking swirl, Running
brighter, Waiting amber, Done green, Problem pink.

Done in this pass:
- Floating control rebuilt to the approved layout; status/detail text
  wired to companion state, messages, task start and result.
- Settings nav is text only. Panes are only Models, Voice, Safety,
  Doctor, About (History is its own view).
- Removed junk panes/options: General, Shortcuts, Privacy, Remote,
  appearance, buddy preview, guide-ink preview, autostart/autoupdate
  toggles, PTT recording, private-app picker (whole screen only),
  exclude-apps, per-app notes, hidden Live provider/model/key fields,
  STT engine/language pickers, spoken-replies toggle, pointer
  tolerance, confirmation preview button.
- Settings now opens Models (it opened the hidden General pane).
- README/About: inspired by Freefall credit, own design, any-AI story.

Still to clean next (needs care, not rushed):
- Hidden legacy popover view and its Live chips/feed code.
- Dead Live provider pricing/fetch code in main.js.
- Repo junk: rebrand images, build-kit, extension, archive/packaging
  leftovers, Freefall/ assembled folder name, ~/.freefall paths.
- MCP/HTTP bridge so ChatGPT and other tool-using AIs can pair over
  the relay as tools; today relay pairing needs a WebSocket agent
  (Muse), while ChatGPT/Claude work through in-app sign-in.
- Push via Gaurav's browser (his instruction), then laptop rebuild
  and verify: orb phases, Talk, Settings, Stop, Call Muse, pairing.
