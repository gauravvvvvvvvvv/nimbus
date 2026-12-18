"""Only localhost and the Rust client's synthetic display and input."""
import json, os, pathlib, subprocess, tempfile, time, urllib.request
root = pathlib.Path("Freefall").resolve()
python = root / "brain/python/python.exe"
with tempfile.TemporaryDirectory() as temp:
    cfg = pathlib.Path(temp) / ".config/freefall/config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text('provider="openai-compatible:muse"\ndecider="local"\n[base_urls]\nopenai-compatible="http://127.0.0.1:18895/v1"\n')
    env = dict(USERPROFILE=temp, HOME=temp, MUSE_AGENT_PORT="0", NIMBUS_READY_FILE=str(pathlib.Path(temp)/"test.ready"),
               SystemRoot=os.environ["SystemRoot"], TEMP=temp, TMP=temp)
    children = []
    def launch(*cmd):
        children.append(subprocess.Popen(cmd,env=env,cwd=temp))
        return children[-1]
    try:
        planner = launch(python,root/"agent/muse_agent.py")
        ready = pathlib.Path(env.pop("NIMBUS_READY_FILE"))
        for _ in range(100):
            if ready.exists():
                break
            time.sleep(.05)
        pid, port = ready.read_text().split()
        assert int(pid)==planner.pid and int(port)>0
        base = f"http://127.0.0.1:{port}"
        env["FREEFALL_OPENAI_COMPATIBLE_BASE_URL"]=base+"/v1"
        print("Testing per-launch planner URL", base)
        brain = launch(python,"-I","-m","freefall.cli","serve","--host","127.0.0.1","--port","18896","--only-named-hosted")
        time.sleep(5)
        assert brain.poll() is None
        cli = launch(root/"bin/freefall-windows.exe","--fake","--brain","ws://127.0.0.1:18896/v1/session","--mode","dry-run","--text","describe fixture")
        url = base+"/muse/"
        received = False
        for _ in range(25):
            if cli.poll() is not None:
                break
            req = json.load(urllib.request.urlopen(url+"next",timeout=4))
            if req.get("type") == "planner_request":
                print("Fixture frame length",len(req["image"] or ""))
                assert req["image"] and "describe fixture" in req["text"]
                received = True
                data = json.dumps(dict(id=req["id"],lines='done "fixture verified"')).encode()
                urllib.request.urlopen(urllib.request.Request(url+"reply",data=data,headers={"Content-Type":"application/json"}))
        assert cli.wait(timeout=5) == 0 and received
    finally:
        for proc in reversed(children):
            if proc.poll() is None:
                proc.terminate()
            proc.wait()
