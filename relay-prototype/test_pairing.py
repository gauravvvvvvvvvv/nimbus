"""Pairing/session hardening tests: approve, deny, timeout, expire,
revoke, scope gating, one active console, rate/size limits, bridge
integration and the E2E channel. Run with the upstream venv python:

  ../upstream/.venv/bin/python test_pairing.py
"""
import asyncio, base64, json, os, subprocess, sys, tempfile, time
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed
import e2e

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
procs = []


def start(args, env=None):
    p = subprocess.Popen([PY] + args, cwd=HERE,
                         env={**os.environ, **(env or {})},
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    procs.append(p)
    return p


async def recv(ws, timeout=5):
    return json.loads(await asyncio.wait_for(ws.recv(), timeout))


async def recv_until(ws, type_, timeout=8):
    deadline = time.time() + timeout
    seen = []
    while time.time() < deadline:
        m = await recv(ws, max(0.1, deadline - time.time()))
        seen.append(m)
        if m.get("type") == type_:
            return m, seen
    raise AssertionError(f"never got {type_}, saw {seen}")


async def expect_closed(ws):
    try:
        while True:
            await asyncio.wait_for(ws.recv(), 5)
    except ConnectionClosed:
        return
    raise AssertionError("connection not closed")


async def agent_client(url, code):
    ws = await connect(url, max_size=8 * 1024 * 1024)
    await ws.send(json.dumps({"code": code, "role": "agent"}))
    assert (await recv(ws))["type"] == "joined"
    return ws


async def console_client(url, code, scopes, **extra):
    ws = await connect(url, max_size=8 * 1024 * 1024)
    await ws.send(json.dumps({"code": code, "role": "console",
                              "label": "test", "requested_scopes": scopes,
                              **extra}))
    return ws


async def decide(agent, approve, scopes=None, ttl=60):
    req = await recv_until(agent, "pairing_request")
    msg = {"type": "pairing_decision", "request_id": req[0]["request_id"],
           "approve": approve}
    if approve:
        msg.update({"scopes": scopes or [], "ttl_seconds": ttl})
    await agent.send(json.dumps(msg))
    return req[0]


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    assert cond, name


async def main():
    # ---------------------------------------------------------- e2e units
    a = bytes.fromhex("a546e36bf0527c9d3b16154b82465edd62144c0ac1fc5a18506a2244ba449ac4")
    u = bytes.fromhex("e6db6867583030db3594c1a424b15f7c726624ec26b3353b10a903a6d0ab1c4c")
    check("rfc7748 x25519 vector",
          e2e.x25519(a, u).hex() ==
          "c3da55379de9c6908e94ea4df28d084f32eccf03491c71f754b4075577a28552")
    key = bytes.fromhex("808182838485868788898a8b8c8d8e8f909192939495969798999a9b9c9d9e9f")
    nonce = bytes.fromhex("070000004041424344454647")
    aad = bytes.fromhex("50515253c0c1c2c3c4c5c6c7")
    pt = (b"Ladies and Gentlemen of the class of '99: If I could offer you "
          b"only one tip for the future, sunscreen would be it.")
    ct = e2e.aead_encrypt(key, nonce, pt, aad)
    check("rfc8439 aead tag", ct[-16:].hex() == "1ae10b594f09e26a7e902ecbd0600691")
    check("aead roundtrip", e2e.aead_decrypt(key, nonce, ct, aad) == pt)

    url = "ws://127.0.0.1:8792"
    start(["relay.py", "8792"], {"RELAY_PAIRING_TIMEOUT": "2"})
    await asyncio.sleep(1)

    # ------------------------------------------- approve + scope + gating
    agent = await agent_client(url, "code-approve1")
    console = await console_client(
        url, "code-approve1", ["observe", "dry-run", "drive", "planner"])
    pending = await recv(console)
    check("console pending first", pending["type"] == "pairing_pending")
    # Task before approval must not reach the agent.
    await console.send(json.dumps({"type": "task", "mode": "dry-run",
                                   "text": "too soon"}))
    err = await recv(console)
    check("pre-pairing task gated", err.get("error") == "not_paired")
    # Agent grants a subset; drive withheld.
    await decide(agent, True, scopes=["observe", "dry-run", "planner"])
    paired = await recv(console)
    check("paired with subset scopes",
          paired["type"] == "paired"
          and paired["scopes"] == ["dry-run", "observe", "planner"])
    started = await recv(agent)
    check("agent session_started", started["type"] == "session_started")
    # Out-of-scope task denied at relay, never forwarded.
    await console.send(json.dumps({"type": "task", "mode": "drive",
                                   "text": "click stuff"}))
    err = await recv(console)
    check("drive scope_denied at relay", err.get("error") == "scope_denied")
    try:
        leaked = await recv(agent, 0.4)
        check("drive task not forwarded", False)
    except asyncio.TimeoutError:
        check("drive task not forwarded", True)
    # In-scope task forwarded; agent frame flows back.
    await console.send(json.dumps({"type": "task", "mode": "dry-run",
                                   "text": "open notepad"}))
    fwd = await recv(agent)
    check("dry-run task forwarded", fwd.get("text") == "open notepad")
    await agent.send(json.dumps({"type": "screen", "jpeg_b64": "AAAA"}))
    check("frame forwarded in session", (await recv(console))["type"] == "screen")
    # One active console: a second console is refused.
    console2 = await console_client(url, "code-approve1", ["observe"])
    err = await recv(console2)
    check("second console refused",
          err.get("error") == "console_already_active")
    await expect_closed(console2)
    # Revoke frees the slot; a fresh console can pair afterwards.
    await agent.send(json.dumps({"type": "revoke_session",
                                 "reason": "owner revoked"}))
    revoked = await recv(console)
    check("revoke notified", revoked["type"] == "session_revoked")
    await expect_closed(console)
    console3 = await console_client(url, "code-approve1", ["observe"])
    check("re-pair pending after revoke",
          (await recv(console3))["type"] == "pairing_pending")
    await decide(agent, True, scopes=["observe"])
    check("re-paired after revoke", (await recv(console3))["type"] == "paired")
    await recv(agent)  # session_started
    await console3.close(); await agent.close()

    # --------------------------------------------------------------- deny
    agent = await agent_client(url, "code-deny0001")
    console = await console_client(url, "code-deny0001", ["dry-run"])
    await recv(console)
    await decide(agent, False)
    denied = await recv(console)
    check("deny notified", denied["type"] == "pairing_denied")
    await expect_closed(console)
    await agent.close()

    # ------------------------------------------------------------ timeout
    agent = await agent_client(url, "code-timeout1")
    console = await console_client(url, "code-timeout1", ["dry-run"])
    await recv(console)
    timed_out, _ = await recv_until(console, "pairing_timeout", 6)
    check("pairing timeout notified", timed_out["type"] == "pairing_timeout")
    await expect_closed(console)
    await agent.close()

    # ------------------------------------------------------------- expire
    agent = await agent_client(url, "code-expire01")
    console = await console_client(url, "code-expire01", ["dry-run"])
    await recv(console)
    await decide(agent, True, scopes=["dry-run"], ttl=2)
    check("expire-test paired", (await recv(console))["type"] == "paired")
    await recv(agent)  # session_started
    expired, _ = await recv_until(console, "session_expired", 6)
    check("session expiry notified", expired["type"] == "session_expired")
    await expect_closed(console)
    agent_msg, _ = await recv_until(agent, "session_expired", 3)
    check("agent told of expiry", agent_msg["type"] == "session_expired")
    await agent.close()

    # --------------------------------------------- rate + size limits
    url2 = "ws://127.0.0.1:8793"
    start(["relay.py", "8793"],
          {"RELAY_PAIRING_TIMEOUT": "30", "RELAY_CONSOLE_RATE": "20"})
    await asyncio.sleep(1)
    agent = await agent_client(url2, "code-limits01")
    console = await console_client(url2, "code-limits01", ["dry-run"])
    await recv(console)
    await decide(agent, True, scopes=["dry-run"])
    await recv(console); await recv(agent)
    for _ in range(15):
        await console.send(json.dumps({"type": "ping"}))
    got_rate_limited = False
    try:
        for _ in range(20):
            m = await recv(console, 3)
            if m.get("error") == "rate_limited":
                got_rate_limited = True
                break
    except (asyncio.TimeoutError, ConnectionClosed):
        pass
    check("rate limit enforced", got_rate_limited)
    await console.close(); await agent.close()

    agent = await agent_client(url2, "code-limits02")
    console = await console_client(url2, "code-limits02", ["dry-run"])
    await recv(console)
    await decide(agent, True, scopes=["dry-run"])
    await recv(console); await recv(agent)
    await console.send(json.dumps({"type": "task", "mode": "dry-run",
                                   "text": "x" * 70000}))
    err = await recv(console)
    check("oversize console message rejected",
          err.get("error") == "message_too_large")
    await expect_closed(console)
    await agent.close()

    # --------------------------------------- bridge integration (plaintext)
    audit = tempfile.mktemp(suffix=".jsonl")
    start(["agent_bridge.py", url, "code-bridge01",
           "--fake-cmd", "echo bridge-task-done"],
          {"FREEFALL_PAIRING_POLICY": "auto-approve",
           "FREEFALL_AUDIT_LOG": audit})
    await asyncio.sleep(1)
    console = await console_client(
        url, "code-bridge01", ["observe", "dry-run", "drive", "planner"])
    await recv(console)
    paired = await recv(console)
    check("bridge caps scopes at ceiling",
          "drive" not in paired["scopes"] and "dry-run" in paired["scopes"])
    await console.send(json.dumps({"type": "task", "mode": "drive",
                                   "text": "nope"}))
    check("bridge session drive denied",
          (await recv(console)).get("error") == "scope_denied")
    await console.send(json.dumps({"type": "task", "mode": "dry-run",
                                   "text": "hello"}))
    result, seen = await recv_until(console, "result", 10)
    check("bridge task result ok", result.get("ok") is True)
    check("bridge streamed frame",
          any(m["type"] == "screen" for m in seen))
    await console.close()
    await asyncio.sleep(0.3)
    events = [json.loads(l)["event"] for l in open(audit)]
    check("audit has pairing+task",
          "pairing_approved" in events and "task_start" in events
          and "task_end" in events)

    # ------------------------------------------------- bridge E2E session
    audit2 = tempfile.mktemp(suffix=".jsonl")
    start(["agent_bridge.py", url, "code-bridge02",
           "--fake-cmd", "echo e2e-task-done"],
          {"FREEFALL_PAIRING_POLICY": "auto-approve",
           "FREEFALL_AUDIT_LOG": audit2, "FREEFALL_E2E": "1"})
    await asyncio.sleep(1)
    cpriv, cpub = e2e.generate_keypair()
    console = await console_client(
        url, "code-bridge02", ["observe", "dry-run", "planner"],
        pubkey=base64.b64encode(cpub).decode(),
        fingerprint=e2e.fingerprint(cpub))
    await recv(console)
    paired = await recv(console)
    check("e2e paired with agent key", bool(paired.get("agent_pubkey")))
    channel = e2e.Channel("console", cpriv,
                          base64.b64decode(paired["agent_pubkey"]), cpub,
                          paired["session_id"])
    # Plaintext payload must be refused by the bridge in E2E mode.
    await console.send(json.dumps({"type": "task", "mode": "dry-run",
                                   "text": "plaintext"}))
    # Tampered envelope must be dropped, not crash the bridge.
    env = channel.encrypt({"type": "observe"})
    bad = dict(env, ct=base64.b64encode(b"\x00" * 40).decode())
    await console.send(json.dumps(bad))
    # Real encrypted task; replies arrive as envelopes only.
    await console.send(json.dumps(channel.encrypt(
        {"type": "task", "mode": "dry-run", "text": "secret task"})))
    result, types = None, []
    deadline = time.time() + 10
    while time.time() < deadline and result is None:
        m = await recv(console, 5)
        types.append(m["type"])
        assert m["type"] == "e2e", f"plaintext leaked from bridge: {m}"
        payload = channel.decrypt(m)
        if payload["type"] == "result":
            result = payload
    check("e2e task result ok", bool(result and result.get("ok")))
    check("relay saw ciphertext only", set(types) == {"e2e"})
    await console.close()
    await asyncio.sleep(0.3)
    events2 = [json.loads(l)["event"] for l in open(audit2)]
    check("audit plaintext refused + tamper dropped",
          "plaintext_refused" in events2
          and "e2e_decrypt_failed" in events2)

    print("PAIRING TESTS OK")


try:
    asyncio.run(main())
finally:
    for p in procs:
        p.terminate()
