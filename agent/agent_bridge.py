"""Laptop agent bridge: relay console <-> freefall-windows client.

Runs on the Windows laptop. Connects OUT to the relay (no inbound ports).
A console that knows the pairing code only reaches the waiting room:
this bridge must approve the pairing request (scopes + TTL) before any
task or frame flows. Approval policy:

  FREEFALL_PAIRING_POLICY=prompt       (default) ask in this terminal,
                                       showing label, requested scopes
                                       and the console key fingerprint
  FREEFALL_PAIRING_POLICY=auto-approve approve requested scopes that are
                                       within FREEFALL_ALLOWED_MODES
                                       (tests / tailnet-only use)
  FREEFALL_PAIRING_POLICY=deny         refuse every console

Approved scopes are always capped by FREEFALL_ALLOWED_MODES (default
observe,dry-run,guide,planner; acting modes opt-in). Sessions expire
(FREEFALL_PAIRING_TTL seconds, default 1800), expiry/revocation stops
any running task, and every pairing/task event is audit-logged.

FREEFALL_E2E=1: payloads after pairing travel as X25519 +
ChaCha20-Poly1305 envelopes (e2e.py); the relay sees ciphertext only.
Plaintext task/observe messages are then refused.

Usage:
  python agent_bridge.py wss://relay.example PAIRING_CODE
  python agent_bridge.py ws://127.0.0.1:8791 testcode123 --fake-cmd "echo done"
Env:
  FREEFALL_WINDOWS_BIN  path to freefall-windows (default: freefall-windows)
"""
import asyncio, base64, io, json, os, shlex, sys, time
from websockets.asyncio.client import connect

BIN = os.environ.get("FREEFALL_WINDOWS_BIN", "freefall-windows")
# Scope ceiling Gaurav set for this agent. Default is read/plan only;
# acting modes must be opted in explicitly, and a pairing approval can
# only grant a subset of this.
ALLOWED = set(os.environ.get(
    "FREEFALL_ALLOWED_MODES", "observe,dry-run,guide,planner").split(","))
AUDIT = os.environ.get("FREEFALL_AUDIT_LOG", "freefall-audit.jsonl")
POLICY = os.environ.get("FREEFALL_PAIRING_POLICY", "prompt")
TTL = int(os.environ.get("FREEFALL_PAIRING_TTL", "1800"))
E2E = os.environ.get("FREEFALL_E2E") == "1"


def audit(event, **kw):
    with open(AUDIT, "a") as f:
        f.write(json.dumps({"ts": time.time(), "event": event, **kw}) + "\n")


def grab_frame_b64():
    try:
        from PIL import ImageGrab
        img = ImageGrab.grab()
        img.thumbnail((1600, 1600))
        buf = io.BytesIO(); img.save(buf, "JPEG", quality=72)
        return base64.b64encode(buf.getvalue()).decode()
    except Exception:
        from agent_stub import fake_frame
        return fake_frame("screen (stub frame: no capture here)")


class Bridge:
    def __init__(self, ws, fake_cmd=None):
        self.ws, self.fake_cmd, self.proc = ws, fake_cmd, None
        self.session = None        # {session_id, scopes, expires_at}
        self.channel = None        # e2e.Channel when FREEFALL_E2E=1
        self.pending_console_pub = None
        if E2E:
            import e2e
            self.e2e = e2e
            self.priv, self.pub = e2e.generate_keypair()
        else:
            self.e2e, self.priv, self.pub = None, None, None

    # ------------------------------------------------------------ sending
    async def send_raw(self, obj):
        await self.ws.send(json.dumps(obj))

    async def send(self, obj):
        """Session payload: encrypted when E2E is on, else plaintext."""
        if self.channel is not None:
            await self.send_raw(self.channel.encrypt(obj))
        else:
            await self.send_raw(obj)

    async def frame(self):
        if not self.session_live():
            return  # never stream frames outside an approved session
        await self.send({"type": "screen", "jpeg_b64": grab_frame_b64()})

    # ------------------------------------------------------------ session
    def session_live(self):
        return bool(self.session
                    and time.time() < self.session["expires_at"])

    def scope_ok(self, scope):
        return (self.session_live() and scope in self.session["scopes"]
                and scope in ALLOWED)

    async def end_session(self, event, reason=""):
        audit(event, reason=reason,
              session_id=(self.session or {}).get("session_id"))
        self.session = None
        self.channel = None
        self.pending_console_pub = None
        if self.proc:
            self.proc.terminate()

    async def revoke(self, reason="revoked by owner"):
        await self.send_raw({"type": "revoke_session", "reason": reason})
        await self.end_session("session_revoked_local", reason)

    # ------------------------------------------------------------ pairing
    async def handle_pairing_request(self, m):
        requested = set(m.get("requested_scopes") or [])
        grantable = sorted(requested & ALLOWED)
        audit("pairing_request", label=m.get("label"),
              requested=sorted(requested),
              fingerprint=m.get("fingerprint"))
        print(f"\nPairing request from {m.get('label') or 'console'}"
              f"\n  requested scopes: {sorted(requested)}"
              f"\n  grantable (within your ceiling): {grantable}"
              f"\n  key fingerprint: {m.get('fingerprint') or '(none, plaintext)'}",
              flush=True)
        approve, scopes = False, grantable
        if POLICY == "auto-approve":
            approve = bool(grantable)
        elif POLICY == "deny":
            approve = False
        else:  # prompt the owner in this terminal
            loop = asyncio.get_running_loop()
            answer = await loop.run_in_executor(None, input,
                "Approve? Enter = grant grantable scopes, "
                "type scopes comma-separated to narrow, n = deny: ")
            answer = answer.strip().lower()
            if answer == "":
                approve = bool(grantable)
            elif answer != "n":
                scopes = sorted(set(answer.split(",")) & set(grantable))
                approve = bool(scopes)
        if E2E and not m.get("pubkey"):
            approve = False  # E2E required but console sent no key
        decision = {"type": "pairing_decision",
                    "request_id": m.get("request_id"),
                    "approve": approve}
        if approve:
            decision.update({"scopes": scopes, "ttl_seconds": TTL})
            if E2E:
                self.pending_console_pub = base64.b64decode(m["pubkey"])
                decision["agent_pubkey"] = base64.b64encode(self.pub).decode()
                decision["agent_fingerprint"] = self.e2e.fingerprint(self.pub)
            audit("pairing_approved", scopes=scopes, ttl=TTL,
                  fingerprint=m.get("fingerprint"))
            print(f"Approved scopes {scopes} for {TTL}s", flush=True)
        else:
            decision["reason"] = "denied by owner"
            audit("pairing_denied", requested=sorted(requested))
            print("Denied.", flush=True)
        await self.send_raw(decision)

    async def handle_session_started(self, m):
        self.session = {"session_id": m["session_id"],
                        "scopes": set(m.get("scopes") or []),
                        "expires_at": m["expires_at"]}
        if E2E:
            self.channel = self.e2e.Channel(
                "agent", self.priv, self.pub, self.pending_console_pub,
                m["session_id"])
        audit("session_started", session_id=m["session_id"],
              scopes=sorted(self.session["scopes"]), e2e=E2E)
        print(f"Session {m['session_id']} scopes "
              f"{sorted(self.session['scopes'])} e2e={E2E}", flush=True)

    # -------------------------------------------------------------- tasks
    async def run_task(self, m):
        mode = m.get("mode", "dry-run")
        if mode not in ("dry-run", "background", "guide", "drive"):
            return await self.send({"type": "error", "error": "bad_mode"})
        if not self.scope_ok(mode):
            audit("scope_denied", mode=mode, text=m.get("text"),
                  session_scopes=sorted((self.session or {}).get("scopes", [])))
            return await self.send({"type": "error", "error": "scope_denied",
                                    "mode": mode,
                                    "allowed": sorted(ALLOWED)})
        audit("task_start", mode=mode, text=m.get("text"),
              private=m.get("private"))
        if self.fake_cmd:
            cmd = shlex.split(self.fake_cmd)
        else:
            cmd = [BIN, "--mode", mode, "--text", m.get("text", "")]
            if m.get("private"):
                cmd += ["--private", m["private"]]
            if m.get("yes"):
                cmd += ["--yes"]
        await self.frame()
        self.proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT)

        async def pump():
            async for line in self.proc.stdout:
                await self.send({"type": "log",
                                 "line": line.decode(errors="replace").rstrip()})

        async def frames():
            while self.proc.returncode is None:
                await asyncio.sleep(1.0)
                if self.proc.returncode is None:
                    await self.frame()
        await asyncio.gather(pump(), frames(), self.proc.wait())
        await self.frame()
        audit("task_end", mode=mode, exit=self.proc.returncode)
        await self.send({"type": "result", "ok": self.proc.returncode == 0,
                         "exit": self.proc.returncode, "mode": mode,
                         "text": m.get("text")})
        self.proc = None

    async def handle_payload(self, m):
        """Decrypted/plaintext console payload inside a session."""
        t = m.get("type")
        if t == "task":
            if self.proc:
                await self.send({"type": "error", "error": "task_running"})
            else:
                asyncio.create_task(self.run_task(m))
        elif t == "observe":
            if not self.scope_ok("observe"):
                audit("scope_denied", mode="observe")
                await self.send({"type": "error", "error": "scope_denied",
                                 "mode": "observe"})
            else:
                audit("observe")
                await self.frame()
        elif t == "planner_reply":
            if not self.scope_ok("planner"):
                audit("scope_denied", mode="planner")
                await self.send({"type": "error", "error": "scope_denied",
                                 "mode": "planner"})
            else:
                audit("planner_reply", id=m.get("id"))
                # Forwarded to the brain planner endpoint by muse_agent;
                # the bridge only logs it in this prototype.
                await self.send({"type": "planner_reply_ack",
                                 "id": m.get("id")})
        elif t == "stop":
            audit("stop")
            if self.proc:
                self.proc.terminate()
            await self.send({"type": "result", "ok": True,
                             "summary": "stopped"})

    async def handle(self, m):
        t = m.get("type")
        if t == "pairing_request":
            await self.handle_pairing_request(m)
        elif t == "session_started":
            await self.handle_session_started(m)
        elif t in ("session_expired", "session_revoked"):
            await self.end_session(t, m.get("reason", ""))
        elif t == "pairing_timeout":
            audit("pairing_timeout")
            print("Pairing request timed out.", flush=True)
        elif t == "e2e":
            if self.channel is None:
                audit("e2e_unexpected")
                return
            try:
                payload = self.channel.decrypt(m)
            except Exception as e:
                audit("e2e_decrypt_failed", error=str(e))
                return
            await self.handle_payload(payload)
        elif t in ("task", "observe", "stop", "planner_reply"):
            if E2E:
                audit("plaintext_refused", type=t)
                return  # no plaintext payloads when E2E is required
            await self.handle_payload(m)
        # joined/error/pong: nothing to do


async def main():
    url, code = sys.argv[1], sys.argv[2]
    fake = None
    if "--fake-cmd" in sys.argv:
        fake = sys.argv[sys.argv.index("--fake-cmd") + 1]
    async with connect(url, max_size=8 * 1024 * 1024) as ws:
        bridge = Bridge(ws, fake)
        hello = {"code": code, "role": "agent"}
        if E2E:
            hello["pubkey"] = base64.b64encode(bridge.pub).decode()
            hello["fingerprint"] = bridge.e2e.fingerprint(bridge.pub)
        await ws.send(json.dumps(hello))
        print("bridge joined", await ws.recv(), flush=True)
        print(f"pairing policy={POLICY} ceiling={sorted(ALLOWED)} "
              f"ttl={TTL}s e2e={E2E}", flush=True)
        async for raw in ws:
            await bridge.handle(json.loads(raw))


if __name__ == "__main__":
    asyncio.run(main())
