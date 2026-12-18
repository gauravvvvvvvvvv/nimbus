"""Muse-side relay console CLI. No Tailscale, no inbound anything:
Muse dials the relay as a console, the laptop agent dialed it too.

Library use (tests, Muse tooling):
    c = await Console(relay, code).connect()
    await c.task("open notepad", "dry-run")
    req = await c.wait_for("planner_request")
    await c.planner_reply(req["id"], 'done "ok"')

CLI:
  muse_console.py --relay wss://relay.example --code CODE status
  muse_console.py --code CODE task "open notepad" --mode dry-run \
      --wait-planner --reply 'done "ok"'
  muse_console.py --code CODE interactive   # stdin commands, JSON events
Interactive commands: task <mode> <text> | status | stop |
  reply <id> <lines...> | leave
Events print as JSON lines. Pairing: owner approves in the Freefall app;
this waits up to --pair-timeout (default 70s).
Env: FREEFALL_RELAY_URL, FREEFALL_PAIRING_CODE.
Deps: websockets (bundled brain pin) + stdlib.
"""
import argparse, asyncio, base64, hashlib, json, os, re, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
from websockets.asyncio.client import connect

DEFAULT_SCOPES = ["observe", "dry-run", "guide", "planner", "drive"]
# E2E envelopes on by default, mirroring relay_agent (FREEFALL_E2E=0
# disables). Payloads queue until the agent's e2e_hello arrives.
import e2e as _e2e
E2E_ON = True
_PAYLOAD_TYPES = {"task", "status", "observe", "planner_reply", "stop", "voice_reply"}
TOKEN_FILE = os.environ.get(
    "FREEFALL_TOKEN_FILE",
    os.path.join(os.path.expanduser("~"), ".freefall", "muse-session.json"))


def room_for_login_code(code):
    norm = re.sub(r"[^A-Za-z0-9]", "", code or "").upper()
    return hashlib.sha256(norm.encode()).hexdigest()


def save_token(relay, session, secret):
    os.makedirs(os.path.dirname(TOKEN_FILE) or ".", exist_ok=True)
    data = {"secret": secret, "relay": relay, "room": session.get("room"),
            "session_token": session["session_token"],
            "scopes": session["scopes"],
            "expires_at": session["expires_at"]}
    with open(TOKEN_FILE, "w", opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
        json.dump(data, f)
    try:
        os.chmod(TOKEN_FILE, 0o600)
    except OSError:
        pass
    return data


def load_token():
    try:
        data = json.load(open(TOKEN_FILE))
    except Exception:
        return None
    if not data.get("session_token") or \
            time.time() >= data.get("expires_at", 0):
        return None
    return data


class Console:
    def __init__(self, relay, code=None, scopes=None, label="muse",
                 login_code=None, token=None, room=None, secret=""):
        self.relay = relay
        if login_code:
            login_code, secret = _e2e.login_keys(login_code)
        self.secret = secret
        self.login_code, self.token = login_code, token
        self.code = room or code or (
            room_for_login_code(login_code) if login_code else None)
        self.scopes = scopes or DEFAULT_SCOPES
        self.label = label
        self.ws = None
        self.session = None
        self.events = asyncio.Queue()
        self._reader = None
        self.e2e_priv, self.e2e_pub = _e2e.generate_keypair() \
            if E2E_ON else (None, None)
        self.channel = None
        self._e2e_queue = []
        self._e2e_agent_pub = None  # agent hello seen pre-paired

    async def connect(self, pair_timeout=70):
        url = self.relay if "room=" in self.relay else \
            self.relay + ("&" if "?" in self.relay else "?") + "room=" + self.code
        try:
            self.ws = await connect(url, max_size=8 * 1024 * 1024,
                                    ping_interval=20, ping_timeout=20,
                                    proxy=True)
        except TypeError:  # older websockets without proxy kwarg
            self.ws = await connect(url, max_size=8 * 1024 * 1024)
        hello = {"code": self.code, "role": "console",
                 "label": self.label, "requested_scopes": self.scopes}
        if self.login_code:
            hello["login_code"] = self.login_code
        if self.token:
            hello["session_token"] = self.token
        await self.ws.send(json.dumps(hello))
        self._reader = asyncio.create_task(self._read())
        ev = await self.wait_for(
            ("paired", "pairing_denied", "pairing_timeout", "error"),
            timeout=pair_timeout, keep=("pairing_pending",))
        if ev["type"] != "paired":
            raise RuntimeError(f"pairing failed: {ev}")
        self.session = ev
        if E2E_ON and self._e2e_agent_pub:
            hello, self._e2e_agent_pub = self._e2e_agent_pub, None
            await self._e2e_setup(hello)
        if E2E_ON:
            # Announce our pubkey inside an e2e-type envelope (the
            # relay forwards those opaquely); agent replies e2e_hello.
            await self.ws.send(json.dumps({
                "type": "e2e",
                "hello_pubkey": base64.b64encode(self.e2e_pub).decode(),
                "fingerprint": _e2e.fingerprint(self.e2e_pub)}))
        return self

    async def _read(self):
        try:
            async for raw in self.ws:
                m = json.loads(raw)
                if m.get("type") == "e2e_hello" and E2E_ON \
                        and not self.channel:
                    if not self.session:  # raced paired; stash
                        self._e2e_agent_pub = m
                        continue
                    await self._e2e_setup(m)
                    continue
                if m.get("type") == "e2e":
                    if not self.channel:
                        continue
                    try:
                        m = self.channel.decrypt(m)
                    except Exception as e:
                        await self.events.put(
                            {"type": "e2e_error", "error": str(e)})
                        continue
                elif m.get("type") in _PAYLOAD_TYPES | {"planner_request", "task_ack", "planner_reply_ack", "stopped"}:
                    continue
                await self.events.put(m)
        except Exception as e:
            await self.events.put({"type": "disconnected", "error": str(e)})

    async def _e2e_setup(self, m):
        try:
            self.channel = _e2e.Channel(
                "console", self.e2e_priv,
                base64.b64decode(m["pubkey"]), self.e2e_pub,
                self.session["session_id"] + self.secret)
        except Exception as e:
            await self.events.put({"type": "e2e_error", "error": str(e)})
            return
        queued, self._e2e_queue = self._e2e_queue, []
        for obj in queued:
            await self.send(obj)
        await self.events.put({"type": "e2e_ready",
                               "fingerprint": m.get("fingerprint")})

    async def wait_for(self, types, timeout=30, keep=()):
        """Next event of `types`; other events are re-queued in order."""
        if isinstance(types, str):
            types = (types,)
        held, deadline = [], asyncio.get_event_loop().time() + timeout
        try:
            while True:
                left = deadline - asyncio.get_event_loop().time()
                if left <= 0:
                    raise asyncio.TimeoutError(
                        f"no {types} within {timeout}s")
                ev = await asyncio.wait_for(self.events.get(), left)
                if ev.get("type") in types:
                    return ev
                if ev.get("type") not in keep:
                    held.append(ev)
                else:
                    print(json.dumps(ev), flush=True)
        finally:
            for ev in held:
                await self.events.put(ev)

    async def send(self, obj):
        if E2E_ON and obj.get("type") in _PAYLOAD_TYPES:
            if self.channel is None:
                self._e2e_queue.append(obj)
                return
            obj = self.channel.encrypt(obj)
        await self.ws.send(json.dumps(obj))

    async def task(self, text, mode="dry-run", private=None):
        await self.send({"type": "task", "text": text, "mode": mode,
                         "private": private})

    async def status(self):
        await self.send({"type": "status"})

    async def stop(self):
        await self.send({"type": "stop"})

    async def revoke_token(self):
        await self.send({"type": "revoke_token"})

    async def voice_reply(self, rid, text, task=None, mode="dry-run"):
        await self.send({"type": "voice_reply", "id": rid, "text": text,
                         "task": task, "mode": mode})

    async def planner_reply(self, rid, lines):
        await self.send({"type": "planner_reply", "id": rid, "lines": lines})

    async def close(self):
        try:
            await self.send({"type": "leave"})
        except Exception:
            pass
        if self._reader:
            self._reader.cancel()
        if self.ws:
            await self.ws.close()


def transcribe_voice(ev):
    """Save utterance WAV; transcribe if whisper-cli/module present.
    Else transcript=None: Muse reads the saved file / asks repeat.
    Honest latency: utterance-based, not realtime duplex."""
    import shutil, subprocess
    d = os.path.join(os.path.expanduser("~"), ".freefall", "voice")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{ev.get('id','utt')}.wav")
    with open(path, "wb") as f:
        f.write(base64.b64decode(ev.get("audio_b64", "")))
    out = {"type": "voice_utterance", "id": ev.get("id"),
           "duration_ms": ev.get("duration_ms"), "wav": path,
           "transcript": None}
    cli = shutil.which("whisper-cli") or os.path.expanduser(
        "~/.freefall/stt/whisper-cli")
    model = os.path.expanduser("~/.freefall/stt/ggml-small.en-q5_1.bin")
    if os.path.exists(cli) and os.path.exists(model):
        try:
            r = subprocess.run([cli, "-m", model, "-f", path, "-l", "en",
                                "-nt", "-np"], capture_output=True,
                               text=True, timeout=120)
            out["transcript"] = " ".join(r.stdout.split())
            out["stt"] = "whisper.cpp small.en"
        except Exception as e:
            out["stt_error"] = repr(e)
    else:
        out["stt"] = "none in VM: transcript unavailable, wav saved"
    return out

async def amain(a):
    scopes = a.scopes.split(",") if a.scopes else None
    if a.cmd == "approve":
        # Sign in with Muse: code from the app (user pasted it in
        # chat); owner still confirms in the app pill before the
        # relay mints the scoped session token.
        c = Console(a.relay, scopes=scopes, login_code=a.login_code)
    elif a.code:
        c = Console(a.relay, a.code, scopes=scopes)
    else:
        saved = load_token()
        if not saved:
            raise SystemExit("no --code and no saved session token; "
                             "run: muse_console.py approve <code>")
        c = Console(a.relay or saved["relay"], scopes=scopes,
                    token=saved["session_token"], room=saved["room"], secret=saved["secret"])
    await c.connect(pair_timeout=a.pair_timeout)
    if c.session.get("session_token"):
        save_token(a.relay, c.session, c.secret)
    print(json.dumps({"type": "paired", "scopes": c.session["scopes"],
                      "expires_at": c.session["expires_at"],
                      "resumed": bool(c.session.get("resumed")),
                      "token_saved": bool(c.session.get("session_token")),
                      "token_file": TOKEN_FILE}), flush=True)
    try:
        if a.cmd == "approve":
            await c.status()
            print(json.dumps(await c.wait_for("status", 15)), flush=True)
        elif a.cmd == "connect":
            await c.status()
            print(json.dumps(await c.wait_for("status", 15)), flush=True)
        elif a.cmd == "revoke":
            await c.revoke_token()
            try:
                os.remove(TOKEN_FILE)
            except OSError:
                pass
            print(json.dumps({"type": "token_revoked"}), flush=True)
        elif a.cmd == "status":
            await c.status()
            print(json.dumps(await c.wait_for("status", 15)), flush=True)
        elif a.cmd == "stop":
            await c.stop()
            print(json.dumps(await c.wait_for("stopped", 15)), flush=True)
        elif a.cmd == "task":
            await c.task(a.text, a.mode, a.private)
            print(json.dumps(await c.wait_for(
                ("task_ack", "error"), 15)), flush=True)
            if a.wait_planner:
                req = await c.wait_for("planner_request", a.planner_timeout)
                print(json.dumps({k: v for k, v in req.items()
                                  if k != "image"} | {
                    "image_len": len(req.get("image") or "")}), flush=True)
                if a.reply:
                    await c.planner_reply(req["id"], a.reply)
                    print(json.dumps(await c.wait_for(
                        "planner_reply_ack", 15)), flush=True)
            await c.status()
            print(json.dumps(await c.wait_for("status", 15)), flush=True)
        elif a.cmd == "interactive":
            async def printer():
                while True:
                    ev = await c.events.get()
                    if ev.get("type") == "voice_utterance":
                        ev = await asyncio.to_thread(transcribe_voice, ev)
                    print(json.dumps(ev), flush=True)
            asyncio.create_task(printer())
            loop = asyncio.get_event_loop()
            while True:
                line = await loop.run_in_executor(None, sys.stdin.readline)
                if not line:
                    break
                parts = line.strip().split(" ", 2)
                if not parts or not parts[0]:
                    continue
                if parts[0] == "task" and len(parts) == 3:
                    await c.task(parts[2], parts[1])
                elif parts[0] == "reply" and len(parts) == 3:
                    await c.planner_reply(parts[1],
                                          parts[2].replace("\\n", "\n"))
                elif parts[0] == "voice" and len(parts) == 3:
                    # voice <id> <text...>  |  voice <id> <text> || task <mode> <task>
                    text, task, mode = parts[2], None, "dry-run"
                    if " || task " in text:
                        text, rest = text.split(" || task ", 1)
                        mode, task = rest.split(" ", 1)
                    await c.voice_reply(parts[1], text, task, mode)
                elif parts[0] in ("status", "stop"):
                    await getattr(c, parts[0])()
                elif parts[0] in ("leave", "quit"):
                    break
    finally:
        await c.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--relay", default=os.environ.get(
        "FREEFALL_RELAY_URL", "wss://freefall-relay.mail-518.workers.dev"))
    p.add_argument("--code", default=os.environ.get("FREEFALL_PAIRING_CODE"))
    p.add_argument("--scopes", default="")
    p.add_argument("--pair-timeout", type=int, default=70)
    sub = p.add_subparsers(dest="cmd", required=True)
    ap = sub.add_parser("approve", help="Sign in with Muse: approve a "
                        "login code from the app, save session token")
    ap.add_argument("login_code")
    ap.add_argument("--scopes", default="dry-run,guide,observe,planner,drive")
    sub.add_parser("connect", help="resume with saved token")
    sub.add_parser("revoke", help="revoke saved token at the relay")
    sub.add_parser("status"); sub.add_parser("stop")
    sub.add_parser("interactive")
    t = sub.add_parser("task")
    t.add_argument("text"); t.add_argument("--mode", default="dry-run")
    t.add_argument("--private", default=None)
    t.add_argument("--wait-planner", action="store_true")
    t.add_argument("--planner-timeout", type=int, default=120)
    t.add_argument("--reply", default="")
    a = p.parse_args()
    # approve carries its own --scopes (after the code); others use the
    # global one. argparse puts the subparser value in the same dest.
    asyncio.run(amain(a))
