# Freefall remote relay prototype

Loop: console (Muse browser / phone) -> relay -> agent bridge (laptop)
-> freefall-windows client + brain. Agent dials out; no inbound ports.

- `relay.py` — rooms by pairing code, pairing approval, session
  expiry/revocation, size/rate limits. Stores nothing.
- `console.html` — browser console: request scopes, pairing state,
  live screen, mode, task box, stop, leave. Plaintext prototype (see E2E).
- `agent_bridge.py` — laptop side: approves/denies pairing (prompt by
  default), caps scopes, spawns the real `freefall-windows` per task,
  streams output + frames, audit-logs everything.
- `e2e.py` — X25519 + ChaCha20-Poly1305 channel (see below).
- `relay_agent.py` — laptop side, relay-first: dials OUT to the relay
  (no inbound ports, no Tailscale, no firewall rules), bridges console
  task/stop/status/planner messages to `muse_agent.py` HTTP, streams
  brain planner requests back, reconnects with backoff, persists a
  high-entropy pairing code and writes `~/.freefall/relay-status.json`
  for the shell. Pairing approval via the shell pill
  (`/muse/pairing-request` -> `/muse/pairing-decision` on muse_agent).
- `muse_console.py` — Muse-side CLI/library: pair, task, status, stop,
  planner wait/reply, interactive JSON-lines mode.
- `cloudflare/` — Worker + Durable Object relay, same protocol,
  wrangler.toml + deploy steps. Not deployed.
- `agent_stub.py`, `test_loop.py`, `test_pairing.py`,
  `test_relay_agent.py` — VM-testable fakes and tests. Run with the
  upstream venv python: `../upstream/.venv/bin/python test_relay_agent.py`

## Pairing and session protocol

The pairing code is a room name, not a credential. Knowing it only
gets a console into the waiting room.

1. Agent connects: `{code, role:"agent", pubkey?, fingerprint?}`.
2. Console connects: `{code, role:"console", label, requested_scopes,
   pubkey?, fingerprint?}` and gets `{type:"pairing_pending",
   request_id, expires_in}`. One pending console and one active
   console per room; extras are refused and closed.
3. Relay forwards `{type:"pairing_request", request_id, label,
   requested_scopes, fingerprint}` to the agent. Before approval the
   relay forwards nothing else in either direction: console tasks get
   `not_paired`, agent frames get `no_active_session`.
4. Agent decides: `{type:"pairing_decision", request_id, approve,
   scopes, ttl_seconds, agent_pubkey?, agent_fingerprint?}`. Granted
   scopes are intersected with requested scopes at the relay, and the
   bridge additionally caps them at its own ceiling
   (`FREEFALL_ALLOWED_MODES`, default `observe,dry-run,guide,planner`).
   Deny closes the console (`pairing_denied`); no decision within
   `RELAY_PAIRING_TIMEOUT` (60s) closes it (`pairing_timeout`).
5. On approval: console gets `{type:"paired", session_id, scopes,
   expires_at, ttl_seconds, agent_pubkey, agent_fingerprint}`, agent
   gets `session_started`. TTL is clamped to `RELAY_MAX_TTL` (8h).
6. During the session the relay checks plaintext task modes against
   the approved scopes (`scope_denied`, never forwarded); `stop`
   always passes. The bridge re-checks every scope itself, including
   on decrypted E2E payloads, and refuses to stream frames outside a
   live session.
7. End of session: TTL expiry (`session_expired`), agent revocation
   (`{type:"revoke_session"}` -> `session_revoked`), console
   `{type:"leave"}`, or either side disconnecting. The console socket
   is closed in all cases and must re-pair; the bridge stops any
   running task on expiry/revocation.

Bridge approval policy (`FREEFALL_PAIRING_POLICY`): `prompt` (default,
owner approves in the bridge terminal, can narrow scopes), `auto-approve`
(tests/tailnet only), `deny`. `FREEFALL_PAIRING_TTL` sets the granted
TTL (default 1800s).

Limits (env-tunable, see relay.py header): console messages 64 KiB,
agent messages 4 MiB (frames), console 120 msgs/min, agent 1200/min
token buckets, 3 rate violations close the socket, room cap 1000,
pairing codes 8-128 chars `[A-Za-z0-9_-]`.

## E2E encryption

Goal: the relay routes ciphertext and metadata only. It must never see
screen frames, task text or planner lines.

Design:

- Each side generates an ephemeral X25519 keypair per session
  (production: also a long-term device identity key, pinned after
  first pairing, so a swapped key is visible).
- Console pubkey + fingerprint travel in its hello and in the
  `pairing_request` the owner approves; agent pubkey + fingerprint
  travel in the approval. Fingerprint = first 128 bits of
  SHA-256(pubkey), grouped hex (`XXXX-XXXX-...`), shown on both ends.
  The owner compares the console fingerprint at approval time against
  what the console displays; this is what stops a malicious relay
  MITM-ing the key exchange. TOFU pinning after first approval.
- Shared secret = X25519(my_priv, peer_pub); all-zero output rejected
  (small-order peer key). Session keys via HKDF-SHA256 with
  salt = SHA-256("freefall-e2e-v1" || agent_pub || console_pub ||
  session_id) and per-direction info strings
  (`freefall-e2e-v1 agent->console` / `console->agent`), so the two
  directions never share a key.
- Payloads: ChaCha20-Poly1305 AEAD, envelope
  `{type:"e2e", seq, ct}` (ct = base64(ciphertext||tag)). Nonce =
  4-byte direction prefix (`FFA1`/`FFC1`) + 8-byte big-endian seq;
  seq is monotonic per direction, so nonces never repeat under a
  session key. AAD = `freefall-e2e-v1|<session_id>|<direction>|<seq>`
  binds ciphertext to session, direction and position. Receivers
  reject replayed/out-of-order seq and any tag failure.
- Relay enforcement shrinks to session state, expiry, size and rate;
  scope enforcement on content moves entirely to the bridge (it
  already re-checks). `stop` inside an envelope is still honoured by
  the bridge; the relay cannot prioritise what it cannot read, which
  is fine because rate limits keep the pipe usable.
- Browser: WebCrypto has no ChaCha20-Poly1305 and X25519 support is
  recent/uneven, so the production console uses libsodium-wrappers
  (`crypto_scalarmult` + `crypto_aead_chacha20poly1305_ietf`), same
  wire format. Agent: libsodium or `cryptography`.

Prototype status: `e2e.py` implements the above in pure Python
(RFC 7748 / RFC 8439 test vectors in `test_pairing.py`) and uses the
`cryptography` package when present, same wire format. The bridge
enforces it with `FREEFALL_E2E=1` (plaintext payloads refused, tampered
envelopes dropped and audit-logged; both covered by tests). Pure
Python is not constant-time and is slow on large frames, so it is a
correctness prototype, not the production crypto. `console.html` does
not yet bundle libsodium and remains plaintext-only; a Python console
client in the tests exercises the real E2E path.

## Deployment options (not deployed)

Prices are rough Dec 2026 figures; verify before committing.

| Option | Shape | Cost | Trade-offs |
|---|---|---|---|
| Tailscale-only | No public relay. Console/agent reach each other over the tailnet (bridge or muse_agent listens, or relay on a tailnet node). | Free (personal plan). | Zero new attack surface, identity = tailnet device. But phone/browser must be on the tailnet, and Muse's cloud browser is not; does not meet "command from any browser/phone with nothing installed". Best first test. |
| Cloudflare Workers + Durable Objects | Worker accepts WebSockets, one Durable Object per room holds the pairing/session state machine; hibernatable WebSockets keep idle rooms cheap. Relay code ports from relay.py logic. | Free tier may cover personal use (request/DO limits apply); Workers Paid ~$5/mo removes most caps. | No server to patch, TLS + global edge included, scales to many rooms. Vendor lock-in for the relay only (protocol stays ours); DO storage must hold no frames/keys, state is ephemeral by design. |
| Small VPS | relay.py (or a hardened build) behind Caddy/nginx TLS on e.g. Hetzner CX22-class or Oracle free-tier ARM. | ~EUR 4-6/mo Hetzner; Oracle free tier $0 if capacity available. | Full control, trivially portable, predictable. Owner patches the OS, owns uptime, single region latency, public IP to defend (rate limits + E2E keep blast radius small). |

Recommendation (relay-first, set 2026-12-17): Cloudflare Workers +
Durable Objects is the path. The laptop agent dials out, so no
Tailscale, no inbound ports, no firewall rules; Muse/phone/browser
meet it at the relay. VPS stays the no-vendor fallback. In all cases
the relay is untrusted: E2E on, pairing approval by the owner, short
TTLs.

## Known prototype gaps, in order

1. Frames here are raw screenshots (PIL ImageGrab on Windows). Production
   frames must come through the client's capture path so Private mode
   masking and password-field blackout apply. Never ship raw grab.
2. `console.html` is plaintext; bundle libsodium and implement the E2E
   envelope + fingerprint display there. Long-term device identity keys
   and TOFU pinning are designed above, not implemented; keys are
   ephemeral per session.
3. Confirmations (send/delete/pay/credentials) must route to Gaurav,
   not be auto-approved by the console session. `--yes` in the bridge is
   only for a session he already approved at that scope.
4. No per-IP connection throttling or pairing-code brute-force lockout
   at the relay yet (room/rate caps only); add before any public deploy.
   Pairing codes should be generated high-entropy by the agent, not
   chosen by humans.
5. E2E envelopes are not yet wired into relay_agent/muse_console
   (E2E now wired into relay_agent/muse_console, on by default; FREEFALL_E2E=0 disables).
   Shell must start relay_agent as a sidecar and show the pairing code
   from relay-status.json; not yet integrated into the Tauri shell.

## Quick tunnel alternative (documented 2026-12-17)

Cloudflare quick tunnel (`cloudflared tunnel --url http://127.0.0.1:8795`)
gives the agent console a random public https URL with no account/deploy;
Muse can drive that page like any site, pairing approval still in-app,
token in link required. VM test failed: egress proxy broke the TLS
handshake to api.trycloudflare.com, so unverified here; laptop direct
internet may work. No uptime guarantee; relay remains the product route.

## Sign in with Muse (pairing login)

Like "Sign in with ChatGPT", but for Muse controlling this PC.
Two-sided consent: the code comes from the app, Muse approves with
it, and the owner still confirms in the app pill before any token
exists. No API key, no inbound ports, no Tailscale.

1. App (Settings > Remote > Sign in with Muse) shows a login code
   `XXXX-XXXX-XXXX-XXXX` (~79 bits, no lookalike chars), generated by
   `relay_agent.py`, also in `~/.freefall/relay-status.json`
   (`login_code`, `login_code_expires_at`, `sign_in_state`).
   Room name = `sha256(normalized code)`; the relay only ever stores
   the code's hash. Code is single-use, expires in 10 min
   (`FREEFALL_LOGIN_TTL`), owner denial burns it, expiry/revoke
   rotates to a fresh code automatically.
2. User pastes the code to Muse in chat. Muse runs:
   `muse_console.py approve <code> --scopes dry-run,guide,observe,planner`
   Relay validates the code hash and forwards a `pairing_request`
   (`kind:"login"`) to the agent; nothing else flows yet.
3. Owner confirms in the app pill (scopes shown). Granted scopes are
   intersected with requested at the relay and capped by the agent
   ceiling (`FREEFALL_ALLOWED_MODES`, default
   `observe,dry-run,guide,planner` — no drive/background unless the
   owner raised the ceiling).
4. Relay mints a scoped session token (32 random bytes, TTL =
   session TTL, default 30 min, max 8h), stores only its SHA-256
   hash, sends plaintext once to Muse in `paired.session_token`.
   `muse_console.py` saves it to `~/.freefall/muse-session.json`
   (0600) with room/scopes/expiry. The code is consumed: reuse gets
   `login_code_consumed`.
5. App shows "Connected to Muse" with scopes + expiry and a Revoke
   button (`connected_to_muse` in relay-status; shell polls
   `GET /muse/relay-status`, posts `POST /muse/relay-command`
   `{action:"new_code"|"revoke"}` on muse_agent, relay_agent polls
   the command file).
6. Muse reconnects with the token alone
   (`muse_console.py connect|task|status|stop`, no `--code`): relay
   checks the token hash, resumes the session with the granted
   scopes, no pill (consent was at issuance). Tasks/planner replies
   carry the same scope checks as pairing sessions; `stop` always
   passes.
7. Revoke (app button, agent `revoke_session`, or
   `muse_console.py revoke`) deletes the token hash at the relay,
   ends the session, stops any task, and the agent issues a fresh
   login code. Old token then gets `token_invalid`. Token also dies
   at TTL expiry. Plain console disconnect keeps the token for
   resume until expiry.

Legacy persistent-room pairing still works when
`FREEFALL_PAIRING_CODE` is set or `FREEFALL_LOGIN=0`.
Test: `../upstream/.venv/bin/python test_signin.py` (wrong code,
approve via CLI, scope cap, code reuse, token resume, task/planner,
app revoke, old token denied, fresh code).
