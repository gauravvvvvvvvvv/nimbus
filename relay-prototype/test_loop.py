import asyncio, json, subprocess, sys, time
from websockets.asyncio.client import connect

async def main():
    py = sys.executable
    relay = subprocess.Popen([py, "relay.py", "8791"])
    agent = None
    try:
        time.sleep(1)
        agent = subprocess.Popen([py, "agent_stub.py", "ws://127.0.0.1:8791", "testcode123"])
        time.sleep(1)
        async with connect("ws://127.0.0.1:8791") as ws:
            await ws.send(json.dumps({
                "code": "testcode123", "role": "console",
                "label": "test-loop",
                "requested_scopes": ["observe", "dry-run", "guide", "planner"]}))
            print("pending:", await ws.recv())
            print("paired:", await ws.recv())
            await ws.send(json.dumps({"type": "task", "mode": "dry-run",
                                      "text": "open notepad and type hello"}))
            for _ in range(2):
                m = json.loads(await asyncio.wait_for(ws.recv(), 5))
                print(m["type"], "frame_b64_len=", len(m.get("jpeg_b64", "")),
                      m.get("summary", ""))
            await ws.send(json.dumps({"type": "stop"}))
            print("stop:", await asyncio.wait_for(ws.recv(), 5))
    finally:
        for p in (agent, relay):
            if p: p.terminate()

asyncio.run(main())
print("LOOP OK")
