"""Muse side client: talk to muse_agent.py on the laptop over Tailscale.

Usage:
  muse_client.py status
  muse_client.py task "open notepad" dry-run [private_app]
  muse_client.py next            # wait for planner request, save frame
  muse_client.py reply ID 'type "hello"' 'done "ok"'
  muse_client.py stop
Env: MUSE_AGENT_ADDR (default 100.80.81.113:8795, laptop nimbus)
"""
import json, os, sys, urllib.request

ADDR = os.environ.get("MUSE_AGENT_ADDR", "100.80.81.113:8795")

def opener():
    proxy = os.environ.get("HTTPS_PROXY", "")
    if proxy:
        tunnel = proxy.rsplit(":", 1)[0] + ":3130"
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": tunnel, "https": tunnel}))
    return urllib.request.build_opener()

def req(path, data=None, timeout=40):
    r = urllib.request.Request(
        f"http://{ADDR}{path}",
        data=json.dumps(data).encode() if data else None,
        headers={"Content-Type": "application/json"})
    with opener().open(r, timeout=timeout) as resp:
        return json.loads(resp.read())

if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "status":
        print(json.dumps(req("/muse/status"), indent=1))
    elif cmd == "task":
        m = {"text": sys.argv[2], "mode": sys.argv[3] if len(sys.argv) > 3 else "dry-run"}
        if len(sys.argv) > 4:
            m["private"] = sys.argv[4]
        print(req("/muse/task", m))
    elif cmd == "next":
        m = req("/muse/next")
        if m.get("type") == "planner_request":
            img = m.pop("image", "")
            if img.startswith("data:image"):
                import base64
                path = "/tmp/freefall-frame.jpg"
                open(path, "wb").write(base64.b64decode(img.split(",", 1)[1]))
                m["frame_file"] = path
        print(json.dumps(m, indent=1))
    elif cmd == "reply":
        print(req("/muse/reply", {"id": sys.argv[2],
                                  "lines": "\n".join(sys.argv[3:])}))
    elif cmd == "stop":
        print(req("/muse/stop", {}))
