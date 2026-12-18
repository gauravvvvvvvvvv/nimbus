"""Freefall relay agent: laptop dials OUT to the relay. No inbound ports,
no Tailscale, no firewall rules.

Sits next to muse_agent.py (the local HTTP planner agent the brain talks
to on 127.0.0.1:8795) and bridges it to the relay:

  console --wss--> relay <--wss-- relay_agent --http--> muse_agent
                                                      <- brain planner

- Connects outbound to FREEFALL_RELAY_URL (wss://... in production,
  ws://127.0.0.1:8790 for local tests), registers as role=agent with a
  persistent high-entropy pairing code.
- Pairing: console request is surfaced to the shell app through
  muse_agent's pairing-pending state (approval pill); this process polls
  for the decision and answers the relay. FREEFALL_PAIRING_POLICY=
  auto-approve|deny for tests/headless. Granted scopes are capped by
  FREEFALL_ALLOWED_MODES.
- During a session: console task/stop/status -> muse_agent HTTP;
  planner requests queued by the brain are streamed to the console;
  console planner_reply -> muse_agent /muse/reply, which unblocks the
  brain's planner call. Task log/status stream back as they change.
- Reconnects with exponential backoff + jitter forever.
- Writes ~/.freefall/relay-status.json {code, relay, connected,
  pending_pairing, session} so the shell can show the code and state.

Deps: websockets (pinned in the bundled brain, pyproject websockets==
15.0.1) + stdlib. Run with the brain's python on the laptop.
Env: FREEFALL_RELAY_URL, FREEFALL_PAIRING_CODE, FREEFALL_ALLOWED_MODES,
FREEFALL_PAIRING_POLICY, FREEFALL_PAIRING_TTL, MUSE_AGENT_ADDR
(default 127.0.0.1:8795), FREEFALL_STATUS_FILE, FREEFALL_CODE_FILE.
"""
import asyncio, base64, hashlib, json, os, random, re, secrets, sys, time
import urllib.request, urllib.error
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
try:
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed
    _WS_ERROR = None
except Exception as _e:  # brain python should pin websockets; system
    connect = None        # python may not. Report, never die silently.
    ConnectionClosed = Exception
    _WS_ERROR = f"websockets import failed: {_e!r} (python: {sys.executable})"

RELAY_URL = os.environ.get("FREEFALL_RELAY_URL", "wss://freefall-relay.mail-518.workers.dev")
ALLOWED = set(os.environ.get(
    "FREEFALL_ALLOWED_MODES", "observe,dry-run,planner,drive").split(","))
POLICY = os.environ.get("FREEFALL_PAIRING_POLICY", "prompt")
TTL = int(os.environ.get("FREEFALL_PAIRING_TTL", "1800"))
AGENT_ADDR = os.environ.get("MUSE_AGENT_ADDR", "127.0.0.1:8795")
HOME_DIR = os.path.join(os.path.expanduser("~"), ".freefall")
STATUS_FILE = os.environ.get("FREEFALL_STATUS_FILE",
                             os.path.join(HOME_DIR, "relay-status.json"))
CODE_FILE = os.environ.get("FREEFALL_CODE_FILE",
                           os.path.join(HOME_DIR, "pairing-code"))
COMMAND_FILE = os.environ.get("FREEFALL_COMMAND_FILE",
                              os.path.join(HOME_DIR, "relay-command.json"))
# Sign in with Muse is the default: fresh single-use login code per
# sign-in, shown in the app, pasted to Muse in chat. Legacy persistent
# room code only when FREEFALL_PAIRING_CODE is set or FREEFALL_LOGIN=0.
LOGIN_MODE = os.environ.get("FREEFALL_LOGIN", "1") != "0" and \
    not os.environ.get("FREEFALL_PAIRING_CODE")
LOGIN_TTL = int(os.environ.get("FREEFALL_LOGIN_TTL", "600"))
# E2E envelopes (e2e.py X25519+ChaCha20-Poly1305) on by default:
# after session_started both sides swap ephemeral pubkeys in-band
# (agent: type e2e_hello; console: type e2e with hello_pubkey, the
# only console type the relay forwards opaquely besides stop/ping),
# then every payload (task/status/planner/acks) travels encrypted.
# FREEFALL_E2E=0 disables for debugging; plaintext payloads are then
# refused while E2E is on (stop still passes plaintext, safety).
import e2e as _e2e
E2E_ON = True
_PAYLOAD_TYPES = {"task", "status", "observe", "planner_reply",
                  "task_ack", "stopped", "planner_request",
                  "planner_reply_ack", "voice_utterance", "voice_reply",
                  "voice_reply_ack"}
_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no lookalikes


def make_login_code():
    raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(24))
    return "-".join(raw[i:i + 4] for i in range(0, 24, 4))  # ~79 bits


def normalize_login_code(code):
    return re.sub(r"[^A-Za-z0-9]", "", code or "").upper()


def room_for_login_code(code):
    """Room name = sha256(code): code locates room, relay stores hash."""
    return hashlib.sha256(_e2e.login_keys(code)[0].encode()).hexdigest()


def load_or_make_code():
    code = os.environ.get("FREEFALL_PAIRING_CODE", "")
    if code:
        return code
    try:
        code = open(CODE_FILE).read().strip()
        if len(code) >= 16:
            return code
    except OSError:
        pass
    code = secrets.token_urlsafe(18)  # 24 chars, relay accepts 8-128
    os.makedirs(os.path.dirname(CODE_FILE) or ".", exist_ok=True)
    with open(CODE_FILE, "w") as f:
        f.write(code)
    try:
        os.chmod(CODE_FILE, 0o600)
    except OSError:
        pass
    return code


def log(msg):
    print(f"[relay-agent {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def http(path, data=None, timeout=10):
    """Blocking muse_agent call; run via asyncio.to_thread."""
    req = urllib.request.Request(
        f"http://{AGENT_ADDR}{path}",
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


class RelayAgent:
    def __init__(self, code):
        self.login_code = make_login_code() if LOGIN_MODE else None
        self.login_expires_at = None
        self.secret = _e2e.login_keys(self.login_code)[1] if LOGIN_MODE else ""
        self.granted = set()
        self.deadline = 0
        self.bound_id = None
        self.code = room_for_login_code(self.login_code) \
            if LOGIN_MODE else code
        self.sign_in_state = "waiting_for_muse" if LOGIN_MODE else "legacy"
        self.rotate = False       # reconnect with a fresh login code
        self.token_info = None    # {scopes, expires_at, session_id}
        try:
            with open(COMMAND_FILE) as f:
                self._command_id = json.load(f).get("id")
        except (OSError, ValueError):
            self._command_id = None
        self.ws = None
        self.session = None        # {session_id, scopes, expires_at}
        self.pending = None        # pairing request awaiting shell decision
        self.held_planner = []     # planner requests waiting for a session
        self.last_status = None
        self.e2e_priv, self.e2e_pub = _e2e.generate_keypair() \
            if E2E_ON else (None, None)
        self.channel = None       # e2e.Channel once peer pubkey known
        self._e2e_queue = []      # payloads held until channel ready
        self._e2e_peer_pub = None  # console pubkey seen pre-session
        self.error = _WS_ERROR

    def write_status(self, connected):
        status = {"code": self.login_code or self.code,
                  "relay": RELAY_URL,
                  "connected": connected,
                  "pending_pairing": self.pending,
                  "session": self.session,
                  "allowed_modes": sorted(ALLOWED),
                  "updated_at": time.time(),
                  # Sign in with Muse (shell Remote pane reads these)
                  "login_code": self.login_code,
                  "login_code_expires_at": self.login_expires_at,
                  "sign_in_state": self.sign_in_state,
                  "connected_to_muse": self.token_info,
                  "error": self.error}
        try:
            os.makedirs(os.path.dirname(STATUS_FILE) or ".", exist_ok=True)
            tmp = STATUS_FILE + ".tmp"
            with open(tmp, "w") as f:
                json.dump(status, f)
            os.replace(tmp, STATUS_FILE)
        except OSError as e:
            print(f"[relay-agent] status write failed: {e}", flush=True)

    async def send(self, obj):
        if not self.ws:
            return
        if E2E_ON and obj.get("type") in _PAYLOAD_TYPES:
            if self.channel is None:
                if self.session:
                    self._e2e_queue.append(obj)
                return
            obj = self.channel.encrypt(obj)
        await self.ws.send(json.dumps(obj))

    async def _e2e_hello(self):
        if E2E_ON and self.ws:
            await self.ws.send(json.dumps({
                "type": "e2e_hello",
                "pubkey": base64.b64encode(self.e2e_pub).decode(),
                "fingerprint": _e2e.fingerprint(self.e2e_pub)}))

    async def _e2e_peer(self, pub_b64):
        if not E2E_ON or self.channel:
            return
        if not self.session:  # hello raced session_started; stash
            self._e2e_peer_pub = pub_b64
            return
        try:
            self.channel = _e2e.Channel(
                "agent", self.e2e_priv, self.e2e_pub,
                base64.b64decode(pub_b64), self.session["session_id"] + self.secret)
        except Exception as e:
            print(f"[relay-agent] e2e channel failed: {e}", flush=True)
            return
        print("[relay-agent] e2e channel up", flush=True)
        queued, self._e2e_queue = self._e2e_queue, []
        for obj in queued:
            await self.send(obj)

    # ------------------------------------------------------------ pairing
    async def handle_pairing_request(self, m):
        if self.pending or self.token_info or (LOGIN_MODE and m.get("kind") != "login"):
            log(f"pairing request refused: pending={bool(self.pending)} "
                f"token_active={bool(self.token_info)} kind={m.get('kind')}")
            await self.send({"type": "pairing_decision",
                             "request_id": m.get("request_id"),
                             "approve": False, "scopes": [],
                             "reason": "already_connected_or_busy"})
            return
        requested = set(m.get("requested_scopes") or [])
        grantable = sorted(requested & ALLOWED)
        self.pending = {"request_id": m.get("request_id"),
                        "label": m.get("label"),
                        "requested_scopes": sorted(requested),
                        "fingerprint": m.get("fingerprint"),
                        "kind": m.get("kind", "pairing")}
        if m.get("kind") == "login":
            # Muse approved with the code; owner confirm pill is the
            # second side of consent before any token is minted.
            self.sign_in_state = "awaiting_confirm"
        self.write_status(True)
        print("[relay-agent] pairing request", flush=True)
        approve, scopes = False, []
        if POLICY == "auto-approve" and RELAY_URL.startswith("ws://127.0.0.1:"):
            approve, scopes = bool(grantable), grantable
        elif POLICY == "deny":
            approve = False
        else:  # prompt: shell pill decides via muse_agent endpoints
            approve, scopes = await self.wait_shell_decision(m, grantable)
        self.granted = set(scopes) if approve else set()
        self.deadline = time.time() + TTL if approve else 0
        await self.send({"type": "pairing_decision",
                         "request_id": m.get("request_id"),
                         "approve": approve, "scopes": scopes,
                         "ttl_seconds": TTL})
        self.pending = None
        self.write_status(True)
        if LOGIN_MODE and not approve and m.get("kind") == "login":
            await asyncio.sleep(0.5)  # let relay deliver denial
            self.rotate = True
            if self.ws:
                await self.ws.close()

    async def wait_shell_decision(self, m, grantable):
        """Surface pending in muse_agent, poll for the shell's decision."""
        # Retry surfacing the pill: muse_agent may be restarting or busy
        # with a stale pending entry. Never let the request die silently.
        for attempt in range(20):
            try:
                code, resp = await asyncio.to_thread(
                    http, "/muse/pairing-request", {
                        "id": m["request_id"], "label": m.get("label"),
                        "requested_scopes": grantable,
                        "fingerprint": m.get("fingerprint"),
                        "source": "relay"}, 5)
                log(f"pairing pill surfaced: http={code} {resp}")
                if code == 200:
                    break
            except Exception as e:
                log(f"pairing pill surface failed ({attempt}): {e!r}")
            await asyncio.sleep(2)
        deadline = time.time() + 55  # relay pairing timeout is 60s
        while time.time() < deadline:
            await asyncio.sleep(1)
            try:
                _, s = await asyncio.to_thread(
                    http, "/muse/pairing-pending", None, 5)
            except Exception:
                continue
            if s.get("decision_id") != m["request_id"]:
                continue
            if s.get("approved"):
                return True, grantable
            if s.get("pending") is None and s.get("decided"):
                return False, []
        return False, []

    # ------------------------------------------------------------ console msgs
    def permits(self, scope):
        return bool(self.session and time.time() < self.deadline
                    and scope in self.session["scopes"] and scope in self.granted)

    async def handle_console(self, m):
        t = m.get("type")
        if t in ("status", "observe") and not self.permits("observe"):
            return
        if t == "planner_reply" and not (self.permits("planner") and self.permits("observe")):
            return
        if t == "task" and (m.get("mode", "dry-run") not in ("dry-run", "drive", "background")
                            or not self.permits(m.get("mode", "dry-run"))):
            await self.send({"type": "task_ack", "ok": False,
                             "error": "scope_denied",
                             "mode": m.get("mode", "dry-run")})
            return
        if t == "task":
            code, resp = await asyncio.to_thread(http, "/muse/task", {
                "text": m.get("text", ""), "mode": m.get("mode", "dry-run"),
                "private": m.get("private"), "remote": True}, 35)
            await self.send({"type": "task_ack", "ok": code == 200,
                             "http": code, **resp})
            asyncio.create_task(self.stream_status())
        elif t == "stop":
            code, resp = await asyncio.to_thread(http, "/muse/stop", {})
            await self.send({"type": "stopped", "ok": code == 200, **resp})
        elif t in ("status", "observe"):
            code, resp = await asyncio.to_thread(http, "/muse/status")
            await self.send({"type": "status", "ok": code == 200, **resp})
        elif t == "planner_reply":
            code, resp = await asyncio.to_thread(http, "/muse/reply", {
                "id": m.get("id"), "lines": m.get("lines", "")})
            await self.send({"type": "planner_reply_ack",
                             "ok": code == 200, "id": m.get("id"), **resp})
        elif t == "voice_reply":
            # Call Muse: Muse speaks in app; optional task runs scoped.
            if not (self.permits("planner") and self.permits("observe")):
                return
            code, resp = await asyncio.to_thread(http, "/muse/voice-reply", {
                "id": m.get("id"), "text": m.get("text", "")})
            if m.get("task"):
                mode = m.get("mode", "dry-run")
                if mode in ("dry-run", "drive", "background") and self.permits(mode):
                    await asyncio.to_thread(http, "/muse/task", {
                        "text": m["task"], "mode": mode, "remote": True}, 35)
                    asyncio.create_task(self.stream_status())
            await self.send({"type": "voice_reply_ack",
                             "ok": code == 200, "id": m.get("id")})

    async def stream_status(self):
        """Push status/log changes while a task runs (max ~2 min)."""
        for _ in range(60):
            if not self.permits("observe"):
                return
            try:
                _, s = await asyncio.to_thread(http, "/muse/status")
            except Exception:
                return
            snap = json.dumps(s, sort_keys=True)
            if snap != self.last_status:
                self.last_status = snap
                await self.send({"type": "status", **s})
            if not s.get("task_running"):
                return
            await asyncio.sleep(2)

    async def planner_pump(self):
        """Brain planner requests -> console. Holds them if no session."""
        while True:
            if not (self.channel and self.permits("planner") and self.permits("observe")):
                await asyncio.sleep(.2)
                continue
            session = self.session
            try:
                _, req = await asyncio.to_thread(http, "/muse/next", None, 30)
            except Exception:
                await asyncio.sleep(1)
                continue
            if (req.get("type") == "planner_request" and self.session is session
                    and self.permits("planner") and self.permits("observe")):
                await self.send(req)

    async def voice_pump(self):
        """Call Muse utterances (WAV b64, E2E) -> console."""
        while True:
            if not (self.channel and self.permits("planner")
                    and self.permits("observe")):
                await asyncio.sleep(.5); continue
            try:
                code, item = await asyncio.to_thread(
                    http, "/muse/voice-next", None, 30)
            except Exception:
                await asyncio.sleep(1); continue
            if code == 200 and item.get("type") == "voice_utterance":
                log(f"voice utterance {item.get('duration_ms')}ms -> Muse")
                await self.send(item)

    async def command_pump(self):
        """Shell buttons write relay-command.json {id, action}:
        new_code (Connect Muse) or revoke (disconnect Muse)."""
        while True:
            await asyncio.sleep(1)
            if self.deadline and time.time() >= self.deadline:
                self.rotate = True
                await self.ws.close()
                return
            try:
                cmd = json.load(open(COMMAND_FILE))
            except Exception:
                continue
            if not cmd.get("id") or cmd["id"] == self._command_id:
                continue
            self._command_id = cmd["id"]
            if cmd.get("action") == "revoke":
                print("[relay-agent] revoke requested from app", flush=True)
                await self.send({"type": "revoke_session",
                                 "reason": "revoked in app"})
                if LOGIN_MODE:
                    self.rotate = True
                    if self.ws:
                        await self.ws.close()
            elif cmd.get("action") == "new_code" and LOGIN_MODE:
                # Always rotate, even mid-session: user disconnect +
                # new code must never wait on Muse or get ignored
                # (old guard `and not self.session` silently dropped it).
                log("new_code requested: revoking + rotating room/code")
                try:
                    await self.send({"type": "revoke_session",
                                     "reason": "new code requested in app"})
                except Exception: pass
                self.rotate = True
                if self.ws:
                    await self.ws.close()

    def fresh_login_code(self):
        self.login_code = make_login_code()
        self.secret = _e2e.login_keys(self.login_code)[1] if LOGIN_MODE else ""
        self.granted = set()
        self.deadline = 0
        self.bound_id = None
        self.code = room_for_login_code(self.login_code)
        self.login_expires_at = None
        self.sign_in_state = "waiting_for_muse"
        self.session = None
        self.token_info = None
        self.rotate = False
        self.write_status(False)

    # ------------------------------------------------------------ main loop
    async def run_once(self):
        if E2E_ON:
            self.e2e_priv, self.e2e_pub = _e2e.generate_keypair()
            self.channel = None
            self._e2e_queue = []
        url = RELAY_URL if "room=" in RELAY_URL else \
            RELAY_URL + ("&" if "?" in RELAY_URL else "?") + "room=" + self.code
        # ping keepalive: idle wss through Cloudflare/hibernation was
        # dropping the agent, so pairing saw agent_online=false.
        async with connect(url, max_size=8 * 1024 * 1024,
                           ping_interval=20, ping_timeout=20,
                           close_timeout=5) as ws:
            self.ws = ws
            hello = {"code": self.code, "role": "agent",
                     "label": "freefall-laptop"}
            if LOGIN_MODE and self.login_code:
                # Only register an unconsumed code. Re-registering after
                # pairing resurrected the burned code in the relay.
                hello["login_code_hash"] = self.code  # room == hash
                hello["login_expires_in"] = LOGIN_TTL
                if not self.login_expires_at:
                    self.login_expires_at = time.time() + LOGIN_TTL
                hello["login_expires_in"] = max(
                    30, int(self.login_expires_at - time.time()))
            if self.bound_id:
                hello["session_id"] = self.bound_id
            await ws.send(json.dumps(hello))
            self.error = None
            self.write_status(True)
            print("[relay-agent] connected", flush=True)
            pump = asyncio.create_task(self.planner_pump())
            voice_pump = asyncio.create_task(self.voice_pump())
            cmd_pump = asyncio.create_task(self.command_pump())
            try:
                async for raw in ws:
                    m = json.loads(raw)
                    t = m.get("type")
                    if t == "pairing_request":
                        await self.handle_pairing_request(m)
                    elif t == "session_started":
                        if (not self.granted or time.time() >= self.deadline or
                                not set(m["scopes"]) <= self.granted or
                                self.bound_id not in (None, m["session_id"])):
                            self.rotate = True
                            await ws.close()
                            break
                        self.bound_id = m["session_id"]
                        self.deadline = min(self.deadline, m["expires_at"])
                        self.session = {k: m.get(k) for k in
                                        ("session_id", "scopes",
                                         "expires_at", "ttl_seconds")}
                        self.sign_in_state = "connected"
                        self.token_info = {
                            "scopes": self.session["scopes"],
                            "expires_at": self.session["expires_at"],
                            "session_id": self.session["session_id"]}
                        self.login_code = None  # consumed; token rules now
                        self.login_expires_at = None
                        self.write_status(True)
                        # Fresh E2E channel per session (token resume
                        # is a new console keypair, same session_id):
                        # reset seq/keys or decrypt sees replays.
                        if E2E_ON:
                            self.e2e_priv, self.e2e_pub = \
                                _e2e.generate_keypair()
                            self.channel = None
                            self._e2e_queue = []
                        await self._e2e_hello()
                        if self._e2e_peer_pub:
                            pub, self._e2e_peer_pub = \
                                self._e2e_peer_pub, None
                            await self._e2e_peer(pub)
                        for req in self.held_planner:
                            await self.send(req)
                        self.held_planner = []
                        asyncio.create_task(self.stream_status())
                    elif t in ("session_expired", "session_revoked",
                               "pairing_timeout", "login_code_expired",
                               "login_code_burned"):
                        if t == "session_revoked" and m.get("reason") in (
                                "console disconnected", "console left",
                                "agent offline"):
                            # Token still valid; Muse may resume.
                            self.session = self.channel = None
                            self._e2e_queue.clear()
                            self.write_status(True)
                            continue
                        self.session = None
                        self.channel = None
                        self._e2e_queue = []
                        self.token_info = None
                        self.pending = None
                        self.write_status(True)
                        await asyncio.to_thread(http, "/muse/stop", {})
                        if LOGIN_MODE and t != "pairing_timeout":
                            # Token/code dead: fresh code, fresh room.
                            self.sign_in_state = (
                                "revoked" if t == "session_revoked"
                                else "expired")
                            self.write_status(True)
                            self.rotate = True
                            await ws.close()
                            break
                    elif t == "ping":
                        await self.send({"type": "pong"})
                    elif t == "e2e":
                        if m.get("hello_pubkey"):
                            await self._e2e_peer(m["hello_pubkey"])
                        elif self.channel:
                            try:
                                inner = self.channel.decrypt(m)
                            except Exception as e:
                                print("[relay-agent] e2e decrypt "
                                      f"failed: {e}", flush=True)
                                continue
                            await self.handle_console(inner)
                        else:
                            print("[relay-agent] e2e payload before "
                                  "channel, dropped", flush=True)
                    elif t in ("task", "status", "observe",
                               "planner_reply") and E2E_ON:
                        print(f"[relay-agent] plaintext {t} refused "
                              "(E2E on)", flush=True)
                    elif t in ("task", "stop", "status", "observe",
                               "planner_reply"):
                        await self.handle_console(m)
            finally:
                # A dropped socket is NOT a revoke. Token, granted scopes,
                # deadline and login code survive reconnect in the same
                # room; rotate only on explicit revoke/expiry/denial
                # (self.rotate set by those paths). Rotating here was
                # invalidating Muse's token after one status resume.
                log(f"relay socket closed rotate={self.rotate} "
                    f"token_active={bool(self.token_info)}")
                if self.pending:
                    await asyncio.to_thread(http, "/muse/stop", {})
                self.pending = None
                pump.cancel()
                voice_pump.cancel()
                cmd_pump.cancel()
                self.ws = None
                self.session = None
                self.channel = None
                self._e2e_queue = []
                self.write_status(False)

    async def run_forever(self):
        delay = 1.0
        while True:
            try:
                await self.run_once()
                delay = 1.0
            except (ConnectionClosed, OSError, asyncio.TimeoutError) as e:
                self.error = f"relay connection failed: {e!r}"
                print(f"[relay-agent] disconnected: {e}", flush=True)
            except Exception as e:
                self.error = f"relay agent error: {e!r}"
                print(f"[relay-agent] error: {e}", flush=True)
            self.write_status(False)
            if LOGIN_MODE and self.rotate:
                self.fresh_login_code()
                delay = 1.0
                continue
            # Commands must land even while socket is down/backing off.
            try:
                cmd = json.load(open(COMMAND_FILE))
                if cmd.get("id") and cmd["id"] != self._command_id and \
                        cmd.get("action") in ("revoke", "new_code") and LOGIN_MODE:
                    self._command_id = cmd["id"]
                    log(f"command while offline: {cmd['action']} -> rotate")
                    self.fresh_login_code()
                    delay = 1.0
                    continue
            except Exception:
                pass
            await asyncio.sleep(min(delay, 2) + random.uniform(0, .5))
            delay = min(delay * 2, 15)


if __name__ == "__main__":
    agent = RelayAgent(load_or_make_code())
    # Write status before first connect so the shell shows the code
    # (and any error) even while the relay is unreachable.
    agent.write_status(False)
    if _WS_ERROR:
        print(f"[relay-agent] {_WS_ERROR}", flush=True)
        print("[relay-agent] run with the bundled brain python "
              "(brain\\python\\python.exe), which pins websockets",
              flush=True)
        raise SystemExit(2)

    print(f"relay: {RELAY_URL}  policy: {POLICY}  "
          f"ceiling: {sorted(ALLOWED)}", flush=True)
    asyncio.run(agent.run_forever())
