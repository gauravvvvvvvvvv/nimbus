"""Sign in with Muse loop test, local relay + fake agent.

code (app/status file) -> muse_console approve (owner pill simulated by
auto-approve policy) -> scoped token -> code reuse denied -> token
resume -> task -> planner request/reply -> app revoke (command file)
-> old token denied -> fresh login code issued.
Run: ../upstream/.venv/bin/python test_signin.py
"""
import asyncio, json, os, subprocess, sys, tempfile, threading, time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from muse_console import Console

PY = sys.executable
HERE = os.path.dirname(os.path.abspath(__file__))
RELAY = "ws://127.0.0.1:8792"
AGENT_PORT = "8800"


def brain_planner_call(result):
    payload = {"model": "muse", "stream": True, "messages": [
        {"role": "system", "content": "one command per line"},
        {"role": "user", "content": [
            {"type": "image_url",
             "image_url": {"url": "data:image/jpeg;base64,/9j/fake"}},
            {"type": "text", "text": "type hello in notepad"}]}]}
    req = urllib.request.Request(
        f"http://127.0.0.1:{AGENT_PORT}/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    result["sse"] = urllib.request.urlopen(req, timeout=30).read().decode()


async def expect_fail(console, needle):
    try:
        await console.connect(pair_timeout=10)
    except RuntimeError as e:
        assert needle in str(e), (needle, e)
        print(f"denied as expected ({needle})")
        return
    raise AssertionError(f"expected {needle}, connected instead")


async def main():
    tmp = tempfile.mkdtemp()
    status_file = os.path.join(tmp, "relay-status.json")
    command_file = os.path.join(tmp, "relay-command.json")
    token_file = os.path.join(tmp, "muse-session.json")
    env = {**os.environ,
           "MUSE_AGENT_PORT": AGENT_PORT,
           "MUSE_AGENT_FAKE_CMD": sys.executable + " -V",
           "FREEFALL_RELAY_URL": RELAY,
           "FREEFALL_PAIRING_POLICY": "auto-approve",
           "MUSE_AGENT_ADDR": f"127.0.0.1:{AGENT_PORT}",
           "FREEFALL_STATUS_FILE": status_file,
           "FREEFALL_COMMAND_FILE": command_file,
           "FREEFALL_TOKEN_FILE": token_file,
           "FREEFALL_CODE_FILE": os.path.join(tmp, "pairing-code")}
    env.pop("FREEFALL_PAIRING_CODE", None)  # login mode
    procs = []
    try:
        procs.append(subprocess.Popen([PY, "relay.py", "8792"], cwd=HERE))
        procs.append(subprocess.Popen([PY, "muse_agent.py"], cwd=HERE,
                                      env=env))
        time.sleep(1.5)
        procs.append(subprocess.Popen([PY, "relay_agent.py"], cwd=HERE,
                                      env=env))
        await asyncio.sleep(2)

        status = json.load(open(status_file))
        code = status["login_code"]
        print("login code:", code, "state:", status["sign_in_state"])
        assert code and status["sign_in_state"] == "waiting_for_muse"
        assert status["connected_to_muse"] is None
        assert status["login_code_expires_at"] > time.time()

        # Wrong code: denied, code not consumed by one typo.
        await expect_fail(
            Console(RELAY, login_code="AAAA-AAAA-AAAA-AAAA"),
            "login_code_invalid")

        # Muse approves with the pasted code (CLI, as in chat flow).
        # drive requested too: agent ceiling must cap it out.
        out = subprocess.run(
            [PY, "muse_console.py", "--relay", RELAY, "approve", code,
             "--scopes", "dry-run,guide,observe,planner,drive"],
            cwd=HERE, env=env, capture_output=True, text=True, timeout=30)
        print("approve CLI:", out.stdout.strip().replace("\n", " ")[:300])
        assert out.returncode == 0, out.stderr
        saved = json.load(open(token_file))
        assert saved["session_token"] and saved["room"]
        assert "drive" not in saved["scopes"], saved
        assert set(saved["scopes"]) == {"dry-run", "guide", "observe",
                                        "planner"}
        print("token saved, scopes capped:", saved["scopes"])

        # Single-use: same code again is dead.
        await expect_fail(Console(RELAY, login_code=code),
                          "login_code_consumed")

        # Status shows Connected to Muse with scopes/expiry.
        await asyncio.sleep(0.5)
        status = json.load(open(status_file))
        print("connected_to_muse:", status["connected_to_muse"])
        assert status["sign_in_state"] == "connected"
        assert status["connected_to_muse"]["scopes"] == saved["scopes"]
        assert status["login_code"] is None

        # Resume with token only: task + planner loop.
        console = await Console(RELAY, token=saved["session_token"],
                                room=saved["room"], secret=saved["secret"]).connect(pair_timeout=10)
        assert console.session.get("resumed")
        await console.task("open notepad and type hello", "dry-run")
        ack = await console.wait_for("task_ack", 10)
        assert ack["ok"], ack
        result = {}
        t = threading.Thread(target=brain_planner_call, args=(result,))
        t.start()
        req = await console.wait_for("planner_request", 15)
        await console.planner_reply(req["id"],
                                    'type "hello"\ndone "typed hello"')
        rack = await console.wait_for("planner_reply_ack", 10)
        assert rack["ok"], rack
        t.join(15)
        assert "typed hello" in result["sse"]
        print("token task + planner reply ok")

        await console.task("delete everything", "drive")
        err = await console.wait_for(("error", "task_ack"), 10)  # E2E: agent enforces scopes
        assert err["error"] == "scope_denied", err
        print("drive scope_denied ok")

        # Token must survive reconnects until expiry/revoke (regression:
        # paired -> status resume -> next connect token_invalid).
        await console.ws.close()  # abrupt disconnect, no leave
        await asyncio.sleep(1)
        console = await Console(RELAY, token=saved["session_token"],
                                room=saved["room"], secret=saved["secret"]).connect(pair_timeout=10)
        assert console.session.get("resumed")
        await console.status()
        st = await console.wait_for("status", 10)
        assert st["ok"], st
        await console.close()  # polite leave must not burn token either
        await asyncio.sleep(1)
        console = await Console(RELAY, token=saved["session_token"],
                                room=saved["room"], secret=saved["secret"]).connect(pair_timeout=10)
        assert console.session.get("resumed")
        await console.status()
        st = await console.wait_for("status", 10)
        assert st["ok"], st
        print("token survives abrupt + polite reconnects ok")

        # App Revoke button: command file -> relay revoke -> token dead,
        # fresh login code issued.
        with open(command_file, "w") as f:
            json.dump({"id": "test-revoke-1", "action": "revoke"}, f)
        ev = await console.wait_for("session_revoked", 10)
        print("revoked:", ev)
        await asyncio.sleep(2.5)
        status = json.load(open(status_file))
        print("after revoke:", status["sign_in_state"],
              status["login_code"], status["connected_to_muse"])
        assert status["connected_to_muse"] is None
        assert status["login_code"] and status["login_code"] != code
        assert status["sign_in_state"] == "waiting_for_muse"

        await expect_fail(
            Console(RELAY, token=saved["session_token"],
                    room=saved["room"], secret=saved["secret"]), "token_invalid")
        # Disconnect -> new code -> pair again (agent_online must be true).
        code2 = status["login_code"]
        c2 = await Console(RELAY, login_code=code2).connect(pair_timeout=10)
        await c2.status(); assert (await c2.wait_for("status", 10))["ok"]
        print("re-pair after revoke ok")
        # New code WHILE connected: must rotate immediately, not ignore.
        with open(command_file, "w") as f:
            json.dump({"id": "test-newcode-1", "action": "new_code"}, f)
        await asyncio.sleep(3)
        status = json.load(open(status_file))
        print("after new_code:", status["sign_in_state"], status["login_code"])
        assert status["login_code"] and status["login_code"] != code2
        assert status["connected_to_muse"] is None
        c3 = await Console(RELAY, login_code=status["login_code"]).connect(pair_timeout=10)
        await c3.status(); assert (await c3.wait_for("status", 10))["ok"]
        print("new_code while connected -> re-pair ok")
        print("SIGN-IN LOOP OK")
    finally:
        for p in procs:
            p.terminate()


if __name__ == "__main__":
    asyncio.run(main())
