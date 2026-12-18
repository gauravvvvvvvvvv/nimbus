"""Relay-first loop test, no Tailscale, no inbound laptop ports.

relay.py (local) <- relay_agent.py (outbound) -> muse_agent.py (fake task)
muse_console.Console -> relay -> pairing -> task -> brain planner POST ->
planner_request to console -> planner_reply -> brain SSE lines.
Run: ../upstream/.venv/bin/python test_relay_agent.py
"""
import asyncio, json, os, subprocess, sys, tempfile, threading, time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from muse_console import Console

PY = sys.executable
HERE = os.path.dirname(os.path.abspath(__file__))
CODE = "testcode-relay-first-1234"
RELAY = "ws://127.0.0.1:8791"
AGENT_PORT = "8799"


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


async def main():
    tmp = tempfile.mkdtemp()
    env = {**os.environ,
           "MUSE_AGENT_PORT": AGENT_PORT,
           "MUSE_AGENT_FAKE_CMD": "echo fake-freefall-task",
           "FREEFALL_RELAY_URL": RELAY,
           "FREEFALL_PAIRING_CODE": CODE,
           "FREEFALL_PAIRING_POLICY": "auto-approve",
           "MUSE_AGENT_ADDR": f"127.0.0.1:{AGENT_PORT}",
           "FREEFALL_STATUS_FILE": os.path.join(tmp, "relay-status.json"),
           "FREEFALL_CODE_FILE": os.path.join(tmp, "pairing-code")}
    procs = []
    try:
        procs.append(subprocess.Popen([PY, "relay.py", "8791"], cwd=HERE))
        procs.append(subprocess.Popen([PY, "muse_agent.py"], cwd=HERE,
                                      env=env))
        time.sleep(1.5)
        procs.append(subprocess.Popen([PY, "relay_agent.py"], cwd=HERE,
                                      env=env))
        await asyncio.sleep(1.5)

        # Status file the shell reads: code + connected.
        status = json.load(open(env["FREEFALL_STATUS_FILE"]))
        assert status["code"] == CODE and status["connected"], status
        print("status file ok:", status["code"], "connected")

        console = await Console(RELAY, CODE).connect(pair_timeout=15)
        print("paired scopes:", console.session["scopes"])
        assert "dry-run" in console.session["scopes"]

        await console.task("open notepad and type hello", "dry-run")
        ack = await console.wait_for("task_ack", 10)
        print("task_ack:", ack)
        assert ack["ok"], ack

        # Brain asks the planner; request must reach the console.
        result = {}
        t = threading.Thread(target=brain_planner_call, args=(result,))
        t.start()
        req = await console.wait_for("planner_request", 15)
        print("planner_request:", req["id"], req["text"])
        assert req["text"] == "type hello in notepad"
        await console.planner_reply(req["id"],
                                    'type "hello"\ndone "typed hello"')
        rack = await console.wait_for("planner_reply_ack", 10)
        assert rack["ok"], rack
        t.join(15)
        print("brain SSE:", result["sse"].replace("\n", " ")[:200])
        assert 'type \\"hello\\"' in result["sse"]
        assert "typed hello" in result["sse"]

        await console.status()
        st = await console.wait_for("status", 10)
        print("status:", {k: st.get(k) for k in ("ok", "allowed",
                                                 "task_running", "log")})
        assert st["ok"] and "dry-run" in st["allowed"]

        # Scope denial: drive was never granted. With E2E on the
        # relay cannot read the mode, so the agent enforces scopes
        # on the decrypted task and denies in task_ack.
        await console.task("delete everything", "drive")
        err = await console.wait_for(("error", "task_ack"), 10)
        print("drive denied:", err)
        assert err.get("error") == "scope_denied" and not err.get("ok"), err

        await console.stop()
        stopped = await console.wait_for("stopped", 10)
        assert stopped["ok"], stopped
        await console.close()
        print("RELAY-FIRST LOOP OK")
    finally:
        for p in procs:
            p.terminate()


if __name__ == "__main__":
    asyncio.run(main())
