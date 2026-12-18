# Freefall parity matrix: macOS app vs Windows client

Date: 17 December 2026. Upstream v0.3.0 (8fc22dd), read from README,
`clients/windows/README.md`, `clients/README.md`, `protocol/README.md`,
and the two TODOs in `clients/core/src/` (`runner.rs` drive, `lines.rs` draw).
Status key: Done / Partial / Missing. "Brain" rows are shared Python and
already work for any client that feeds them.

## Core loop
| Feature | Windows | Notes |
|---|---|---|
| Planner, any model provider | Done (brain) | OpenAI/Anthropic/Gemini/OpenRouter/DeepSeek/local/ChatGPT plan |
| Decision model + safety gate | Done (brain) | Offline `local` checker default on Windows launches |
| Instant commands, no model | Done (brain) | Needs client input path to feel instant |
| Commands stream line by line | Done | Protocol + core session |
| Six clocks, replay, bench | Partial | Brain logs; no Windows UI surface |
| MCP server (stdio + HTTP token) | Done (brain) | Local only; remote MCP is our addition |
| Live mode (realtime voice+screen) | Partial | Brain supports; no Windows mic/UI to drive it |
| Routines | Partial | Protocol support; no Windows UI to save/run |
| Per-app notes | Partial | Brain + CLI; no Windows UI |

## Capture and accessibility
| Feature | Windows | Notes |
|---|---|---|
| Full-screen capture, change-gated | Done | Windows.Graphics.Capture, primary monitor only |
| Multi-monitor | Missing | Private picks one monitor at start; no switching |
| Private mode, one app, fail-closed | Done | pid + start time binding, composited on black |
| Exclude an app from capture | Missing | macOS `--exclude-app`; Windows needs masking |
| Accessibility tree, element actions | Done | UI Automation, cached subtree, re-locate before acting |
| Password fields never read | Done | `IsPassword` cached, value never requested |
| Retina/DPI scaling | Done | Per-monitor DPI aware v2, physical pixels |

## Acting
| Feature | Windows | Notes |
|---|---|---|
| Dry-run mode | Done | Default everywhere |
| Background mode, pointer untouched | Done | Needs `--private APP`; UIA patterns + posted messages |
| Drive mode, real mouse/keyboard | Partial | SendInput built + fake-tested; refused by headless binary, never run on a real desktop |
| Guide mode, point and explain | Partial | Refuses acting lines; no overlay to point with |
| Guide drawing (circle/arrow/ink/card) | Missing | `TODO(draw)`; no `draw` capability sent |
| Open app / folder / URL / mailto | Partial | Brain grammar exists; Windows resolution (Start menu, UWP, ShellExecute) to verify |
| Esc twice stops everything | Done | Low-level hooks; elevated windows can swallow it |
| User takeover stops agent | Done | Hooks, tagged agent input ignored |
| Confirmations (send/delete/pay/keys) | Missing UI | No UI means every confirm is denied |
| Held keys released on stop/exit | Done | Tracked in core, released on nack paths |

## Voice
| Feature | Windows | Notes |
|---|---|---|
| Push-to-talk global shortcut | Missing | No GUI, no hotkey |
| Mic capture, partial transcripts | Missing | Brain STT providers ready |
| Local STT (whisper/parakeet/canary) | Partial | Brain/model download exists; Windows client feeds no audio |
| Spoken replies | Missing | Brain `voice.out` capability; no Windows TTS |
| STT language setting | Partial | Brain config only |

## App shell
| Feature | Windows | Notes |
|---|---|---|
| Tray/menu-bar app + popover | Missing | Headless binary + cmd launcher |
| Onboarding (disclosure, model, dry run) | Partial | Terminal consent + printed disclosure only |
| Settings UI | Missing | Config file / env vars only |
| Key storage | Missing | Shell env vars; target Credential Manager |
| Companion overlay + states | Missing | |
| History / task list UI | Missing | stdout only |
| Doctor / readiness | Partial | Brain doctor exists; no Windows app surface |
| Auto-update | Missing | |
| Signed installer | Missing | Unsigned MSI; Smart App Control risk |
| Start at login | Missing | |

## Ours to add (not on macOS either)
| Feature | Status |
|---|---|
| Browser console for Muse, no install on browser side | Planned, Phase 2 |
| Outbound relay, pairing, scopes, session approval | Planned, Phase 2 |
| Remote MCP over HTTPS with scopes + audit | Planned, Phase 4 |

## Nimbus Windows preview, December 18
[Verified paths and open gaps](NIMBUS.md) supersede the earlier relay status. Android is deferred.
