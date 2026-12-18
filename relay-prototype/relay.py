"""Freefall remote relay, hardened prototype.

Rooms keyed by pairing code. One agent (laptop) + ONE console (Muse
browser / phone). The pairing code only gets a console into the waiting
room: no task, frame or planner message flows until the agent approves
the pairing request with an explicit scope set and TTL. Sessions expire,
the agent can revoke at any time, and deny/timeout closes the console.

The relay enforces the session state machine, message size and rate
limits. It is NOT trusted with content in the production design: after
pairing, console<->agent payloads travel as E2E ciphertext envelopes
(see README "E2E encryption" and e2e.py), so the relay sees metadata
only. Plaintext forwarding remains for the local prototype loop; even
then the relay checks task modes against the approved scopes, and the
bridge re-checks them (the bridge is the authority).

Env knobs (tests use small values):
  RELAY_PAIRING_TIMEOUT   seconds to wait for agent decision (60)
  RELAY_MAX_TTL           max session TTL seconds (28800 = 8h)
  RELAY_DEFAULT_TTL       TTL when agent does not specify (1800)
  RELAY_MAX_CONSOLE_BYTES max console->relay message (65536)
  RELAY_MAX_AGENT_BYTES   max agent->relay message (4194304)
  RELAY_CONSOLE_RATE      console msgs per minute (120)
  RELAY_AGENT_RATE        agent msgs per minute (1200)
  RELAY_MAX_ROOMS         room cap (1000)
"""
import asyncio, hashlib, hmac, json, os, re, secrets, sys, time
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

KNOWN_SCOPES = {"observe", "dry-run", "guide", "background", "drive", "planner"}
# Console message type -> scope it needs. stop/ping/leave need none:
# stopping must always work, even on an expired-scope session.
CONSOLE_SCOPE = {"observe": "observe", "status": "observe",
                 "planner_reply": "planner"}
PAIRING_TIMEOUT = float(os.environ.get("RELAY_PAIRING_TIMEOUT", "60"))
MAX_TTL = int(os.environ.get("RELAY_MAX_TTL", "28800"))
DEFAULT_TTL = int(os.environ.get("RELAY_DEFAULT_TTL", "1800"))
MAX_CONSOLE_BYTES = int(os.environ.get("RELAY_MAX_CONSOLE_BYTES", "65536"))
MAX_AGENT_BYTES = int(os.environ.get("RELAY_MAX_AGENT_BYTES", "4194304"))
CONSOLE_RATE = float(os.environ.get("RELAY_CONSOLE_RATE", "120"))   # per min
AGENT_RATE = float(os.environ.get("RELAY_AGENT_RATE", "1200"))      # per min
MAX_ROOMS = int(os.environ.get("RELAY_MAX_ROOMS", "1000"))
CODE_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
LOGIN_TTL = int(os.environ.get("RELAY_LOGIN_TTL", "600"))  # code life
LOGIN_MAX_ATTEMPTS = 5


def sha256_hex(text):
    return hashlib.sha256(text.encode()).hexdigest()


def normalize_login_code(code):
    return re.sub(r"[^A-Za-z0-9]", "", code or "").upper()


class RateLimiter:
    """Token bucket: `per_minute` sustained, burst = 1/4 of that (min 5)."""

    def __init__(self, per_minute):
        self.rate = per_minute / 60.0
        self.capacity = max(5.0, per_minute / 4.0)
        self.tokens = self.capacity
        self.updated = time.monotonic()
        self.violations = 0

    def allow(self):
        now = time.monotonic()
        self.tokens = min(self.capacity,
                          self.tokens + (now - self.updated) * self.rate)
        self.updated = now
        if self.tokens >= 1.0:
            self.tokens -= 1.0
            return True
        self.violations += 1
        return False


class Room:
    def __init__(self, code):
        self.code = code
        self.agent = None            # ws
        self.agent_meta = {}
        self.pending = None          # dict: ws, request_id, meta, task
        self.session = None          # dict: ws, session_id, scopes, expires_at, task
        # Sign in with Muse: single-use login code (hash only) and the
        # scoped session token it mints (hash only). Room name is
        # sha256(normalized login code), so the code locates the room
        # without the relay ever storing it.
        self.login = None            # {hash, expires_at, consumed, attempts, task}
        self.token = None            # {hash, scopes, expires_at, session_id}
        self.lock = asyncio.Lock()


rooms = {}


async def send(ws, obj):
    try:
        await ws.send(json.dumps(obj))
        return True
    except Exception:
        return False


async def close_quietly(ws, code=1000, reason=""):
    try:
        await ws.close(code=code, reason=reason[:120])
    except Exception:
        pass


def clean_scopes(raw):
    if not isinstance(raw, list):
        return set()
    return {s for s in raw if s in KNOWN_SCOPES}


async def expire_session(room, session_id):
    """Background timer: kill the session when its TTL runs out."""
    delay = room.session["expires_at"] - time.time()
    try:
        await asyncio.sleep(max(0.0, delay))
    except asyncio.CancelledError:
        return
    async with room.lock:
        if not room.session or room.session["session_id"] != session_id:
            return
        console = room.session["ws"]
        room.session = None
        room.token = None  # token dies with its session TTL
    await send(console, {"type": "session_expired", "session_id": session_id})
    if room.agent:
        await send(room.agent, {"type": "session_expired",
                                "session_id": session_id})
    await close_quietly(console, 1000, "session expired")


async def end_session(room, event, reason="", clear_token=True):
    """Revoke/leave/agent-gone: notify both sides, close the console.
    Token is cleared except on plain console disconnect / agent offline,
    where Muse may resume with the token until its TTL."""
    async with room.lock:
        session, room.session = room.session, None
        if clear_token:
            room.token = None
    if not session:
        return
    session["task"].cancel()
    msg = {"type": event, "session_id": session["session_id"],
           "reason": reason}
    await send(session["ws"], msg)
    if room.agent:
        await send(room.agent, msg)
    await close_quietly(session["ws"], 1000, event)


async def pairing_timeout(room, request_id):
    try:
        await asyncio.sleep(PAIRING_TIMEOUT)
    except asyncio.CancelledError:
        return
    async with room.lock:
        if not room.pending or room.pending["request_id"] != request_id:
            return
        pending, room.pending = room.pending, None
    await send(pending["ws"], {"type": "pairing_timeout",
                               "request_id": request_id})
    if room.agent:
        await send(room.agent, {"type": "pairing_timeout",
                                "request_id": request_id})
    await close_quietly(pending["ws"], 1000, "pairing timed out")


async def forward_pairing_request(room):
    p = room.pending
    if not p or not room.agent:
        return
    await send(room.agent, {
        "type": "pairing_request",
        "request_id": p["request_id"],
        "console_id": p["meta"].get("console_id"),
        "label": p["meta"].get("label"),
        "requested_scopes": sorted(p["requested_scopes"]),
        "pubkey": p["meta"].get("pubkey"),
        "fingerprint": p["meta"].get("fingerprint"),
        "expires_in": PAIRING_TIMEOUT,
        "kind": p.get("kind", "pairing"),
    })


async def handle_decision(room, msg):
    async with room.lock:
        pending = room.pending
        if not pending or msg.get("request_id") != pending["request_id"]:
            await send(room.agent, {"type": "error",
                                    "error": "no_such_pairing_request"})
            return
        room.pending = None
        pending["task"].cancel()
        console = pending["ws"]
        if not msg.get("approve"):
            session = None
            if pending.get("kind") == "login" and room.login:
                room.login["consumed"] = True  # owner said no: burn code
                room.login["task"].cancel()
        else:
            # Agent cannot grant more than the console asked for.
            if pending.get("kind") == "login" and room.login and \
                    time.time() >= room.login["expires_at"]:
                room.login["consumed"] = True
                await send(console, {"type": "pairing_denied",
                                     "request_id": pending["request_id"],
                                     "reason": "login_code_expired"})
                await close_quietly(console, 1000, "login code expired")
                return
            scopes = clean_scopes(msg.get("scopes")) & pending["requested_scopes"]
            ttl = msg.get("ttl_seconds") or DEFAULT_TTL
            ttl = max(1, min(int(ttl), MAX_TTL))
            session = {
                "ws": pending["ws"],
                "session_id": secrets.token_hex(8),
                "scopes": scopes,
                "expires_at": time.time() + ttl,
                "ttl_seconds": ttl,
            }
            room.session = session
            if pending.get("kind") == "login":
                # Consume the code (single-use) and mint the token.
                # Only its hash is kept; plaintext goes to Muse once.
                if room.login:
                    room.login["consumed"] = True
                    room.login["task"].cancel()
                token = secrets.token_urlsafe(32)
                room.token = {"hash": sha256_hex(token),
                              "scopes": scopes,
                              "expires_at": session["expires_at"],
                              "session_id": session["session_id"]}
                session["token"] = token
    if session is None:
        await send(console, {"type": "pairing_denied",
                             "request_id": pending["request_id"],
                             "reason": msg.get("reason", "")})
        await close_quietly(console, 1000, "pairing denied")
        return
    session["task"] = asyncio.create_task(
        expire_session(room, session["session_id"]))
    base = {"session_id": session["session_id"],
            "scopes": sorted(session["scopes"]),
            "expires_at": session["expires_at"],
            "ttl_seconds": session["ttl_seconds"]}
    paired = {"type": "paired", **base,
              "agent_pubkey": msg.get("agent_pubkey"),
              "agent_fingerprint": msg.get("agent_fingerprint")}
    if session.get("token"):
        paired.update(session_token=session.pop("token"),
                      token_expires_at=session["expires_at"],
                      room=room.code)
    await send(console, paired)
    await send(room.agent, {"type": "session_started", **base,
                            "via": pending.get("kind", "pairing")})


async def login_code_expired(room, login_hash):
    try:
        await asyncio.sleep(max(0.0, room.login["expires_at"] - time.time()))
    except asyncio.CancelledError:
        return
    async with room.lock:
        if not room.login or room.login["hash"] != login_hash or \
                room.login["consumed"]:
            return
        room.login["consumed"] = True
    if room.agent:
        await send(room.agent, {"type": "login_code_expired"})


async def register_login_code(room, hello):
    """Agent registers sha256(login code); relay never sees the code."""
    h = hello.get("login_code_hash") or ""
    if not re.fullmatch(r"[0-9a-f]{64}", h):
        return False
    ttl = hello.get("login_expires_in") or LOGIN_TTL
    ttl = max(30, min(int(ttl), 900))
    async with room.lock:
        if room.session is not None:
            return False
        if room.login:
            room.login["task"].cancel()
        room.login = {"hash": h, "expires_at": time.time() + ttl,
                      "consumed": False, "attempts": 0, "task": None}
        room.login["task"] = asyncio.create_task(
            login_code_expired(room, h))
    return True


def console_msg_allowed(room, ws, msg):
    """Return (ok, error). Gate everything on an approved live session."""
    session = room.session
    if not session or session["ws"] is not ws:
        return False, "not_paired"
    if time.time() >= session["expires_at"]:
        return False, "session_expired"
    t = msg.get("type")
    if t in ("stop", "ping", "leave", "e2e"):
        # e2e envelopes are opaque here; the bridge enforces scopes on
        # the decrypted payload. stop always passes.
        return True, None
    if t == "task":
        mode = msg.get("mode", "dry-run")
        if mode not in KNOWN_SCOPES:
            return False, "bad_mode"
        if mode not in session["scopes"]:
            return False, "scope_denied"
        return True, None
    need = CONSOLE_SCOPE.get(t)
    if need is None:
        return False, "unknown_type"
    if need not in session["scopes"]:
        return False, "scope_denied"
    return True, None


async def handler(ws):
    code = role = None
    room = None
    limiter = None
    try:
        raw = await asyncio.wait_for(ws.recv(), 10)
        if len(raw) > MAX_CONSOLE_BYTES:
            raise ValueError("hello_too_large")
        hello = json.loads(raw)
        code, role = hello.get("code", ""), hello.get("role")
        if role not in ("agent", "console") or not CODE_RE.match(code or ""):
            raise ValueError("bad_hello")
        if code not in rooms and len(rooms) >= MAX_ROOMS:
            raise ValueError("too_many_rooms")
        room = rooms.setdefault(code, Room(code))
        limiter = RateLimiter(AGENT_RATE if role == "agent" else CONSOLE_RATE)

        if role == "agent":
            async with room.lock:
                if room.agent is not None:
                    raise ValueError("agent_already_connected")
                room.agent = ws
                room.agent_meta = hello
            await send(ws, {"type": "joined", "role": role,
                            "pairing_timeout": PAIRING_TIMEOUT,
                            "max_ttl": MAX_TTL})
            if hello.get("login_code_hash"):
                ok = await register_login_code(room, hello)
                await send(ws, {"type": "login_code_registered", "ok": ok,
                                "expires_at": room.login["expires_at"]
                                if ok and room.login else None})
            await forward_pairing_request(room)  # console may be waiting
        elif hello.get("session_token"):
            # Resume with the token minted at sign-in. No code, no pill:
            # consent was given when the token was issued.
            tok = room.token
            if not tok or time.time() >= tok["expires_at"] or not \
                    hmac.compare_digest(sha256_hex(hello["session_token"]),
                                        tok["hash"]):
                await send(ws, {"type": "error", "error": "token_invalid"})
                await close_quietly(ws, 1008, "token invalid")
                return
            async with room.lock:
                if room.session is not None:
                    await send(ws, {"type": "error",
                                    "error": "console_already_active"})
                    await close_quietly(ws, 1000, "console already active")
                    return
                session = {"ws": ws, "session_id": tok["session_id"],
                           "scopes": set(tok["scopes"]),
                           "expires_at": tok["expires_at"],
                           "ttl_seconds": int(tok["expires_at"] - time.time())}
                room.session = session
            session["task"] = asyncio.create_task(
                expire_session(room, session["session_id"]))
            base = {"session_id": session["session_id"],
                    "scopes": sorted(session["scopes"]),
                    "expires_at": session["expires_at"],
                    "ttl_seconds": session["ttl_seconds"]}
            await send(ws, {"type": "paired", "resumed": True,
                            "room": room.code, **base})
            if room.agent:
                await send(room.agent, {"type": "session_started",
                                        "via": "token", **base})
        else:
            requested = clean_scopes(hello.get("requested_scopes")) or \
                {"observe", "dry-run", "guide", "planner"}
            kind = "pairing"
            if hello.get("login_code"):
                kind = "login"
                given = sha256_hex(normalize_login_code(hello["login_code"]))
                login = room.login
                err = None
                if not login:
                    # Wrong code lands in an empty room (room = code
                    # hash); same error as a typo, no oracle.
                    err = "login_code_invalid"
                elif login["consumed"]:
                    err = "login_code_consumed"
                elif time.time() >= login["expires_at"]:
                    err = "login_code_expired"
                elif not hmac.compare_digest(given, login["hash"]):
                    login["attempts"] += 1
                    if login["attempts"] >= LOGIN_MAX_ATTEMPTS:
                        login["consumed"] = True
                        if room.agent:
                            await send(room.agent,
                                       {"type": "login_code_burned"})
                    err = "login_code_invalid"
                if err:
                    await send(ws, {"type": "error", "error": err})
                    await close_quietly(ws, 1008, err)
                    return
            async with room.lock:
                if room.session is not None:
                    await send(ws, {"type": "error",
                                    "error": "console_already_active"})
                    await close_quietly(ws, 1000, "console already active")
                    return
                if room.pending is not None:
                    await send(ws, {"type": "error",
                                    "error": "pairing_already_pending"})
                    await close_quietly(ws, 1000, "pairing already pending")
                    return
                request_id = secrets.token_hex(8)
                room.pending = {"ws": ws, "request_id": request_id,
                                "kind": kind,
                                "meta": hello, "requested_scopes": requested,
                                "task": asyncio.create_task(
                                    pairing_timeout(room, request_id))}
            await send(ws, {"type": "pairing_pending",
                            "request_id": request_id,
                            "requested_scopes": sorted(requested),
                            "agent_online": room.agent is not None,
                            "expires_in": PAIRING_TIMEOUT})
            await forward_pairing_request(room)

        async for raw in ws:
            limit = MAX_AGENT_BYTES if role == "agent" else MAX_CONSOLE_BYTES
            if len(raw) > limit:
                await send(ws, {"type": "error", "error": "message_too_large",
                                "limit": limit})
                await close_quietly(ws, 1009, "message too large")
                return
            if not limiter.allow():
                await send(ws, {"type": "error", "error": "rate_limited"})
                if limiter.violations >= 3:
                    await close_quietly(ws, 1008, "rate limit")
                    return
                continue
            try:
                msg = json.loads(raw)
                assert isinstance(msg, dict)
            except Exception:
                await send(ws, {"type": "error", "error": "bad_json"})
                continue

            if role == "agent":
                t = msg.get("type")
                if t == "pairing_decision":
                    await handle_decision(room, msg)
                elif t == "login_code_register":
                    ok = await register_login_code(room, msg)
                    await send(ws, {"type": "login_code_registered",
                                    "ok": ok,
                                    "expires_at": room.login["expires_at"]
                                    if ok and room.login else None})
                elif t == "revoke_session":
                    await end_session(room, "session_revoked",
                                      msg.get("reason", "revoked by agent"))
                elif t == "ping":
                    await send(ws, {"type": "pong"})
                else:
                    # Frames/results/planner requests flow only inside an
                    # approved live session.
                    session = room.session
                    if not session or time.time() >= session["expires_at"]:
                        await send(ws, {"type": "error",
                                        "error": "no_active_session"})
                    else:
                        await send(session["ws"], msg)
            else:
                if msg.get("type") == "leave":
                    await end_session(room, "session_revoked", "console left",
                                      clear_token=False)
                    return
                if msg.get("type") == "revoke_token":
                    await end_session(room, "session_revoked",
                                      "token revoked by console")
                    return
                if msg.get("type") == "ping":
                    await send(ws, {"type": "pong"})
                    continue
                ok, err = console_msg_allowed(room, ws, msg)
                if not ok:
                    await send(ws, {"type": "error", "error": err,
                                    "mode": msg.get("mode")})
                    if err == "session_expired":
                        await end_session(room, "session_expired")
                        return
                    continue
                if room.agent is None:
                    await send(ws, {"type": "error", "error": "agent_offline"})
                else:
                    await send(room.agent, msg)
    except (ConnectionClosed, asyncio.TimeoutError):
        pass
    except Exception as e:
        await send(ws, {"type": "error", "error": str(e)})
        await close_quietly(ws, 1008, str(e))
    finally:
        if room is not None:
            if role == "agent" and room.agent is ws:
                room.agent = None
                # Session socket dies with the agent; token survives
                # until TTL so Muse can resume when agent returns.
                await end_session(room, "session_revoked", "agent offline",
                                  clear_token=False)
                async with room.lock:
                    pending, room.pending = room.pending, None
                if pending:
                    pending["task"].cancel()
                    await send(pending["ws"], {"type": "pairing_denied",
                                               "reason": "agent offline"})
                    await close_quietly(pending["ws"], 1000, "agent offline")
            elif role == "console":
                async with room.lock:
                    if room.pending and room.pending["ws"] is ws:
                        room.pending["task"].cancel()
                        room.pending = None
                    session = room.session if room.session and \
                        room.session["ws"] is ws else None
                if session:
                    await end_session(room, "session_revoked",
                                      "console disconnected",
                                      clear_token=False)
            if room.agent is None and room.pending is None and \
                    room.session is None and not (
                        room.token and time.time() < room.token["expires_at"]):
                if room.login:
                    room.login["task"].cancel()
                rooms.pop(code, None)


async def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8790
    host = os.environ.get("RELAY_HOST", "127.0.0.1")
    # max_size is the hard transport cap; per-role app limits are lower.
    async with serve(handler, host, port, max_size=MAX_AGENT_BYTES):
        print(f"relay on ws://{host}:{port}", flush=True)
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
