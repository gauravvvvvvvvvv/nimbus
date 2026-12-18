# Freefall relay on Cloudflare (not deployed)

Worker + one Durable Object per pairing-code room. Same protocol as
`../relay.py`: approval gating, scope check, session expiry (DO alarm),
size/rate limits. Stores no frames, tasks or keys; state is ephemeral.
Hibernatable WebSockets keep idle rooms cheap.

## Deploy (when Gaurav says go)

```sh
cd cloudflare
npm i -g wrangler        # or npx wrangler
wrangler login           # Cloudflare account; free tier may cover
                         # personal use, Workers Paid ~$5/mo removes caps
wrangler deploy
```

Relay URL is then `wss://freefall-relay.<account>.workers.dev`.
Clients append `?room=<pairing-code>` automatically
(`relay_agent.py`, `muse_console.py` do this); hello code must match.

Verify: `curl https://freefall-relay.<account>.workers.dev/health`
-> `{"ok":true,"service":"freefall-relay"}`.

Optional custom domain: Workers > freefall-relay > Settings >
Domains & Routes > add `relay.<domain>`, then use `wss://relay.<domain>`.

## Point clients at it

Laptop (shell sidecar / brain python):
`FREEFALL_RELAY_URL=wss://freefall-relay.<account>.workers.dev`
plus `relay_agent.py` running next to `muse_agent.py`. It generates and
persists the pairing code in `~/.freefall/pairing-code` and writes
`~/.freefall/relay-status.json` for the shell to display.

Muse side:
`muse_console.py --relay wss://freefall-relay.<account>.workers.dev
--code <code from app> status`

## Before public deploy

- E2E envelopes on (relay sees ciphertext only; see ../README.md).
  Plaintext mode exists for local prototype only.
- Per-IP throttling / pairing-code brute-force lockout (codes are
  24-char high-entropy from the agent; still add Cloudflare rate
  limiting rule on the route).
- Confirmations (send/delete/pay) route to the owner, never auto-approve.

Sign in with Muse: worker implements the same login-code/token
protocol as relay.py (room = sha256(login code), hashes only,
single-use code, token resume, revoke). State is in DO memory, so a
DO restart drops login/token and both sides sign in again.
