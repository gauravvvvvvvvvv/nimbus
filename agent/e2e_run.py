import json, subprocess, time, urllib.error, urllib.request
from pathlib import Path
import e2e_commands
import drive_local

AUTH = Path.home() / ".freefall" / "agent.auth"
REPORT = Path.home() / ".freefall" / "e2e-report.json"
REPORT_TXT = Path.home() / ".freefall" / "e2e-report.txt"
REPO_TXT = Path(r"C:\Users\Harry\Documents\freefall\e2e-report.txt")

FAIL_MARK = (
    "Rate limited", "Could not", "unavailable", "Didn't catch",
    "Task failed", "No action", "Connection failed", "unsafe",
)

def auth():
    port, owner = AUTH.read_text(encoding="ascii").splitlines()[:2]
    return port.strip(), owner.strip()

def post(action, **body):
    port, owner = auth()
    payload = dict(body, action=action, owner=owner)
    req = urllib.request.Request(
        "http://127.0.0.1:%s/local" % port,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "X-Owner": owner},
        method="POST")
    with urllib.request.urlopen(req, timeout=90) as resp:
        return json.loads(resp.read().decode())

def failed(step):
    s = step or ""
    return any(mark.lower() in s.lower() for mark in FAIL_MARK) or not s

def image_count(name):
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq %s" % name],
            text=True, errors="replace", creationflags=0x08000000)
    except Exception:
        return 0
    return sum(1 for line in out.splitlines() if line.lower().startswith(name.lower()))

def dry(limit=0):
    """Parse and plan only. Never opens windows, types, or steals focus."""
    cmds = e2e_commands.commands()
    if limit:
        cmds = cmds[:limit]
    rows = []
    for i, text in enumerate(cmds, 1):
        planned = drive_local.script_plan(text)
        kinds = [s[0] for s in planned] if planned else []
        ok = bool(planned)
        rows.append({
            "n": i, "text": text, "kinds": kinds, "ok": ok,
            "step": "planned:" + ",".join(kinds) if ok else "unparsed",
        })
    report = {
        "mode": "dry",
        "total": len(rows),
        "passed": sum(1 for r in rows if r["ok"]),
        "failed": [r for r in rows if not r["ok"]],
        "rows": rows,
    }
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("dry passed %s / %s" % (report["passed"], report["total"]))
    return report

def run(limit=0, live=False):
    if not live:
        return dry(limit)
    cmds = e2e_commands.commands()
    if limit:
        cmds = cmds[:limit]
    try:
        post("stop")
    except Exception:
        pass
    time.sleep(0.4)
    rows = []
    for i, text in enumerate(cmds, 1):
        planned = drive_local.script_plan(text)
        kinds = [s[0] for s in planned] if planned else []
        row = {"n": i, "text": text, "kinds": kinds, "ok": False, "step": ""}
        try:
            data = post("heard", text=text)
            hist = data.get("history") or []
            step = hist[0]["step"] if hist else ""
            row["step"] = step
            row["ok"] = not failed(step)
        except Exception as e:
            row["step"] = type(e).__name__ + ": " + str(e)[:160]
            row["ok"] = False
        rows.append(row)
        print("%s %03d %s  %s" % ("OK" if row["ok"] else "NO", i, row["step"][:40], text[:70]))
        pads = image_count("notepad.exe")
        if pads > 2:
            row["ok"] = False
            row["step"] = "Aborted: %s Notepad windows" % pads
            rows[-1] = row
            print("STOP extra Notepad %s" % pads)
            break
        if i % 10 == 0:
            write_reports({
                "mode": "live",
                "total": len(rows),
                "passed": sum(1 for r in rows if r["ok"]),
                "failed": [r for r in rows if not r["ok"]],
                "rows": rows,
            })
        time.sleep(0.15)
    report = {
        "mode": "live",
        "total": len(rows),
        "passed": sum(1 for r in rows if r["ok"]),
        "failed": [r for r in rows if not r["ok"]],
        "rows": rows,
    }
    write_reports(report)
    print("passed %s / %s  report %s" % (report["passed"], report["total"], REPORT_TXT))
    return report

def write_reports(report):
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    lines = [
        "Nimbus e2e  mode=%s  passed=%s/%s" % (
            report.get("mode", ""), report.get("passed"), report.get("total")),
        "",
    ]
    for row in report.get("failed") or []:
        lines.append("FAIL %03d [%s] %s" % (row["n"], row.get("step", ""), row.get("text", "")[:140]))
    if not report.get("failed"):
        lines.append("No failures.")
    text = "\n".join(lines) + "\n"
    REPORT_TXT.write_text(text, encoding="utf-8")
    try:
        REPO_TXT.write_text(text, encoding="utf-8")
    except Exception:
        pass

if __name__ == "__main__":
    import sys
    args = sys.argv[1:]
    live = "--live" in args
    args = [a for a in args if a != "--live"]
    limit = int(args[0]) if args else 0
    rep = run(limit, live=live)
    sys.exit(0 if not rep["failed"] else 1)
