"""Local Windows session broker. Only the owning shell can issue requests."""
import os, sys, threading, hashlib, importlib.util, json, re, subprocess, time, uuid, webbrowser, difflib
from pathlib import Path
from urllib.parse import urlsplit, quote_plus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from collections import deque
from live_local import Live, audio_inputs
import permissions
try:
    import drive_local
except ImportError:
    drive_local = None

BIN=os.getenv("FREEFALL_WINDOWS_BIN","freefall-windows.exe")
OWNER=os.environ.pop("FREEFALL_OWNER_SECRET",None)
PORT=int(os.getenv("NIMBUS_PORT","0"))
LIVE=Live(Path(BIN).parent)
runs={}
history=deque(maxlen=30)
lock=threading.RLock()
backoff={}
def audit(event, **kw):
    print(time.strftime("%Y-%m-%d %H:%M:%S"),event,json.dumps(kw),flush=True)

def _load_sibling(name, *relpaths):
    here = os.path.dirname(os.path.abspath(__file__))
    for rel in relpaths:
        path = os.path.normpath(os.path.join(here, rel))
        if os.path.exists(path):
            spec = importlib.util.spec_from_file_location(
                f"freefall_{name}", path)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = mod  # dataclasses need this
            spec.loader.exec_module(mod)
            return mod
    return None


_login_mod = _load_sibling("login", "login.py", "../providers/login.py",
                           "../../providers/login.py")
_providers_mod = _load_sibling(
    "providers", "providers.py", "../providers/providers.py",
    "../../providers/providers.py")
_login_state = {"chatgpt": None, "claude": None}   # in-flight logins
_cred_mem = {}  # non-Windows fallback only


def _cred_store(provider, cred):
    if _providers_mod is not None and sys.platform == "win32":
        # Windows generic credential blobs are limited to 2560 bytes.
        raw = cred.to_json()
        parts = [raw[i:i+1100] for i in range(0, len(raw), 1100)]
        name = provider + "-login"
        old = _providers_mod.load_key(name) or ""
        slot = "b" if old.startswith("chunks:a:") else "a"
        for i, part in enumerate(parts):
            _providers_mod.store_key(f"{provider}-{slot}-{i}-login", part)
        _providers_mod.store_key(name, f"chunks:{slot}:{len(parts)}")
        if old.startswith("chunks:"):
            _, previous, count = old.split(":")
            for i in range(int(count)):
                _providers_mod.delete_key(f"{provider}-{previous}-{i}-login")
    else:
        _cred_mem[provider] = cred.to_json()


def _cred_load(provider):
    raw = None
    if _providers_mod is not None and sys.platform == "win32":
        raw = _providers_mod.load_key(f"{provider}-login")
        if raw and raw.startswith("chunks:"):
            _, slot, count = raw.split(":")
            raw = "".join(_providers_mod.load_key(f"{provider}-{slot}-{i}-login") or ""
                          for i in range(int(count)))
    else:
        raw = _cred_mem.get(provider)
    if not raw or _login_mod is None:
        return None
    try:
        return _login_mod.Credential.from_json(raw)
    except Exception:
        return None


def refresh_credential(provider):
    """Refresh helper: load stored credential, refresh if stale,
    store back, return it (or None if never signed in)."""
    cred = _cred_load(provider)
    if cred is None or cred.fresh:
        return cred
    fn = {"chatgpt": _login_mod.chatgpt_refresh,
          "claude": _login_mod.claude_refresh}[provider]
    cred = fn(cred)
    _cred_store(provider, cred)
    return cred


def _login_done(provider, cred):
    _cred_store(provider, cred)
    audit("login_done", provider=provider, email=cred.email,
          model=cred.model)
    return {"ok": True, "provider": provider, "email": cred.email,
            "model": cred.model, "expires_at": cred.expires_at}

PROFILE = Path.home() / ".freefall" / "planner.json"
MODEL_LOCK = threading.RLock()
DEFAULT = {"provider":"", "model":"", "baseUrl":""}
HOSTED = {"openai", "anthropic", "gemini", "deepseek", "openrouter"}


def profile():
    if not PROFILE.exists():
        return DEFAULT.copy()
    p=json.loads(PROFILE.read_text(encoding="utf8"))
    return p if p.get("provider") in HOSTED|{"chatgpt","claude","custom","local"} else DEFAULT.copy()


def save_profile(data):
    PROFILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = PROFILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf8")
    tmp.replace(PROFILE)
    return data


def model_action(m):
    action = m.get("action")
    if action == "current":
        p=profile()
        out=dict(p)
        prov=p.get("provider") or ""
        has=False
        if _providers_mod and prov and prov not in ("chatgpt","claude"):
            has=bool(_providers_mod.load_key(prov) or _providers_mod.load_key(prov+"-login"))
        cg=_cred_load("chatgpt")
        cl=_cred_load("claude")
        if prov=="chatgpt":has=bool(cg)
        elif prov=="claude":has=bool(cl)
        out["hasKey"]=has
        out["chatgptEmail"]=cg.email if cg else ""
        out["claudeEmail"]=cl.email if cl else ""
        return out
    provider = m["provider"]
    if provider not in HOSTED | {"chatgpt", "local", "custom", "claude"}:
        raise ValueError("Choose a supported service.")
    base = ""
    vendor = provider
    key = m.get("key","").strip()
    if provider in ("local", "custom"):
        vendor = "openai-compatible"
        base = _providers_mod.check_base_url(vendor, m["baseUrl"].strip().rstrip("/"))
        if provider == "local" and urlsplit(base).hostname not in ("localhost","127.0.0.1","::1"):
            raise ValueError("Use a server on this computer.")
    target = provider if not base else hashlib.sha256(base.encode()).hexdigest()+"-login"
    if provider in ("chatgpt", "claude"):
        cred = refresh_credential(provider)
        if not cred:
            raise ValueError("Sign in first.")
        if provider == "chatgpt":
            data = _login_mod._get_json(_login_mod.CHATGPT_MODELS_URL, {"Authorization":"Bearer "+cred.access_token})
            choices = [{"id":x["slug"], "name":x.get("display_name") or x["slug"]}
                       for x in data.get("models",[]) if x.get("visibility")=="list" and x.get("slug")]
        else:
            choices = [{"id":cred.model, "name":cred.model}]
    else:
        key = key or _providers_mod.load_key(target)
        if provider in HOSTED and not key:
            raise ValueError("Enter your API key to connect.")
        choices = _providers_mod.fetch_models(vendor, base or None, key)
    valid=[]
    excluded=[]
    for item in choices:
        name=item["id"].lower()
        reason=""
        if "latest" in name: reason="Unpinned model"
        elif item.get("vision") is False or re.search("audio|realtime|transcribe|tts|embedding|image|live-|banana|antigravity|deep-research",name):
            reason="Screen input unavailable or unverified"
        if reason: excluded.append(item["id"]+" - "+reason)
        else: valid.append(item)
    choices=valid
    if action=="list":return {"choices":choices,"excluded":excluded}
    if not choices:
        raise ValueError("No screen models found. Check your account or server.")
    model = m.get("model")
    if model not in {x["id"] for x in choices}:
        raise ValueError("That model is unavailable. Choose another.")
    if action != "save":
        raise ValueError("Unknown action.")
    if key and provider not in ("chatgpt","claude"):
        _providers_mod.store_key(target,key)
    return save_profile({"provider":provider, "model":model, "baseUrl":base})


def planner_env(selected):
    provider, model = selected["provider"], selected["model"]
    if provider == "demo":
        return {"FREEFALL_PROVIDER":"fake", "FREEFALL_DECIDER":"local"}
    vendor = {"chatgpt":"openai","claude":"anthropic","local":"openai-compatible",
              "custom":"openai-compatible"}.get(provider,provider)
    service = _providers_mod.get_provider(vendor)
    base = selected["baseUrl"] or service.default_base_url
    if provider in ("chatgpt","claude"):
        cred = refresh_credential(provider)
        if not cred:
            raise ValueError("Sign in again.")
        key = cred.access_token
    else:
        target = provider if not selected["baseUrl"] else hashlib.sha256(base.encode()).hexdigest()+"-login"
        key = _providers_mod.load_key(target) or ""
        if provider in HOSTED and not key:
            raise ValueError("Reconnect your model in Settings.")
    env = {"FREEFALL_PROVIDER":vendor+":"+model, "FREEFALL_DECIDER":"local",
           "FREEFALL_"+vendor.upper().replace("-","_")+"_BASE_URL":base}
    if service.key_envs:
        env[service.key_envs[0]] = key
    return env


def emergency_watch():
    import ctypes
    previous = False
    last = 0
    while True:
        down = bool(ctypes.windll.user32.GetAsyncKeyState(27) & 0x8000)
        if down and not previous:
            now = time.monotonic()
            if now - last < 1.0:
                stop_all()
                last = 0
            else:
                last = now
        previous = down
        time.sleep(.015)


def default_browser():
    import winreg
    prog=""
    try:
        key=winreg.OpenKey(winreg.HKEY_CURRENT_USER,r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice")
        prog=winreg.QueryValueEx(key,"ProgId")[0]
    except OSError:
        prog=""
    exe=""
    if prog:
        try:
            cmd=winreg.QueryValue(winreg.HKEY_CLASSES_ROOT,prog+r"\shell\open\command")
            hit=re.match(r'"([^"]+)"',cmd) or re.match(r"(\S+)",cmd)
            exe=hit.group(1) if hit else ""
        except OSError:
            exe=""
    if exe and Path(exe).is_file():
        return exe
    for cand in (
        Path(os.environ.get("ProgramFiles",""))/"BraveSoftware"/"Brave-Browser"/"Application"/"brave.exe",
        Path(os.environ.get("LOCALAPPDATA",""))/"BraveSoftware"/"Brave-Browser"/"Application"/"brave.exe",
        Path(os.environ.get("ProgramFiles",""))/"Google"/"Chrome"/"Application"/"chrome.exe",
        Path(os.environ.get("LOCALAPPDATA",""))/"Google"/"Chrome"/"Application"/"chrome.exe",
        Path(os.environ.get("ProgramFiles",""))/"Mozilla Firefox"/"firefox.exe",
    ):
        if cand.is_file() and "edge" not in cand.name.casefold():
            return str(cand)
    return ""

def open_target(path):
    if re.match(r"https?://",path,re.I):
        exe=default_browser()
        if not exe:
            raise OSError("No installed browser")
        subprocess.Popen([exe,path],creationflags=subprocess.CREATE_NO_WINDOW)
        return
    os.startfile(path)

def resolve(name):
    import winreg
    name=name.strip()
    if re.match(r"^https?://",name,re.I) and urlsplit(name).hostname:return name
    if name.casefold() in {"windows settings","ms-settings:"}:return "ms-settings:"
    if name.startswith(("\\\\","//")):return
    folder=Path(name).expanduser()
    if not folder.is_absolute():folder=Path.home()/folder
    if folder.is_dir():return str(folder)
    if not re.fullmatch(r"[\w .+()-]+",name):return
    def norm(x):return re.sub(r"[^a-z0-9]","",x.casefold())
    wanted=norm(name.removesuffix(".exe"))
    if wanted=="notepad":return str(Path(os.environ["SystemRoot"])/"System32/notepad.exe")
    best=None
    now=time.monotonic()
    if now-getattr(resolve,"at",0)>30 or not getattr(resolve,"cache",None):
        found=[]
        for key in ("APPDATA","ProgramData"):
            root=Path(os.environ.get(key,""))/"Microsoft/Windows/Start Menu/Programs"
            if root.is_dir():found.extend(root.rglob("*.lnk"))
        resolve.cache,resolve.at=found,now
    for f in resolve.cache:
            words=f.stem.split(" - ")[0].split()
            aliases=[norm(f.stem)]+[norm("".join(w[0] for w in words[:i])+"".join(words[i:])) for i in range(2,len(words))]
            hit=max((a for a in aliases if a and (wanted==a or (len(a)>=4 and (wanted.startswith(a) or a.startswith(wanted))))), default="", key=len)
            if hit and (best is None or len(hit)>best[0]):best=(len(hit),str(f))
    if best:return best[1]
    exe=name if name.lower().endswith(".exe") else name+".exe"
    for hive in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
        try:
            path=winreg.QueryValue(hive,"Software\\Microsoft\\Windows\\CurrentVersion\\App Paths\\"+exe).strip('"')
            if Path(path).is_file():return path
        except OSError:pass
    f=Path(os.environ["SystemRoot"])/"System32"/exe
    if f.is_file():return str(f)

stopped_at=0
speakers=[]

def stop_all(source=None,keep_listening=False):
    global stopped_at, voice_note
    with LIVE.guard:
        if source and LIVE.children.get("mic") is not source:return
    stopped_at=time.monotonic()
    follow["text"]=""
    pending_ask.update(task="",kind="")
    skill.update(mode="",request="",id="")
    with LIVE.guard:
        if source and LIVE.children.get("mic") is not source:return
        if keep_listening:LIVE.cancel_task()
        else:LIVE.mute_mic()
        with lock:
            for r in list(runs.values()):
                r["cancel"]=True
                r["event"].set()
                for key in ("proc","cursor"):
                    if r.get(key) and r[key].poll() is None:r[key].kill()
            runs.clear()
    voice_note=""
    backoff.clear()
    audit("stop")

LIVE.on_stop=stop_all

def answer(i,yes):
    with lock:
        for r in runs.values():
            if i and r.get("question")==i:
                r.update(allowed=yes,question=None)
                r["event"].set()
                return

voice_note=""
pending_ask={"task":"","kind":""}

def speak(text):
    global voice_note
    voice_note=" ".join((text or "").split())[:120]
    if voice_note:
        audit("say",text=voice_note)
        threading.Thread(target=_play_voice,args=(voice_note,),daemon=True).start()

def _play_voice(text):
    try:
        selected=profile()
        if selected.get("provider")!="gemini":return
        key=planner_env(selected).get("GEMINI_API_KEY","")
        if not key:return
        import base64, urllib.request, wave
        body=json.dumps({
            "contents":[{"parts":[{"text":"Speak this once, short and clear, no extra words: "+text}]}],
            "generationConfig":{"responseModalities":["AUDIO"],
                "speechConfig":{"voiceConfig":{"prebuiltVoiceConfig":{"voiceName":"Kore"}}}}
        }).encode()
        req=urllib.request.Request(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-preview-tts:generateContent",
            data=body,headers={"x-goog-api-key":key,"content-type":"application/json"})
        with urllib.request.urlopen(req,timeout=12) as resp:
            data=json.loads(resp.read().decode())
        b64=""
        for cand in data.get("candidates",[]):
            for part in cand.get("content",{}).get("parts",[]):
                inline=part.get("inlineData") or part.get("inline_data") or {}
                if inline.get("data"):b64=inline["data"]
        if not b64:return
        raw=base64.b64decode(b64)
        wav=Path(os.environ.get("TEMP",str(Path.home())))/"nimbus-say.wav"
        if raw[:4]==b"RIFF":
            wav.write_bytes(raw)
        else:
            with wave.open(str(wav),"wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000)
                w.writeframes(raw)
        import winsound
        winsound.PlaySound(str(wav),winsound.SND_FILENAME)
    except Exception:
        pass

def confirm(r,msg,seconds):
    task=r.get("name","")
    if re.search(r"uninstall|remove the app|delete the app|winget",msg or "",re.I) and not asked_harm(task):
        return False
    if permissions.classify(msg)=="allow":return True
    question="Do you really want me to do this? "+(msg or "This needs your permission.")+" Say yes or no."
    speak(question)
    with lock:
        if r.get("cancel"):return False
        r["event"].clear()
        r.update(question=uuid.uuid4().hex,summary=question,allowed=False,step="Waiting for your answer")
    r["event"].wait()
    with lock:
        r["question"]=None
        return r["allowed"] and not r.get("cancel")

def pipe(cmd,env=None):
    return subprocess.Popen(cmd,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,text=True,encoding="utf8",errors="replace",creationflags=subprocess.CREATE_NO_WINDOW)

def write(p,s):
    p.stdin.write(s+"\n")
    p.stdin.flush()

def task(r):
    selected=r["profile"]
    model=selected["model"]
    outcome="No action completed"
    nonce=uuid.uuid4().hex
    executed=0
    try:
        if not model:raise ValueError("Choose a model in Settings")
        wait=backoff.get(model,0)-time.monotonic()
        if wait>0:
            r["step"]="Thinking"
            time.sleep(min(wait,25))
            if r.get("cancel"):return
        def watchdog():
            time.sleep(180)
            if r.get("acted") or r.get("cancel"):return
            proc=r.get("proc")
            if proc and proc.poll() is None:
                r["cancel"]=True
                proc.kill()
        threading.Thread(target=watchdog,daemon=True).start()
        env={**os.environ,**planner_env(selected),"FREEFALL_PILL_NONCE":nonce,"FREEFALL_ALLOW_DRIVE":"1"}
        with lock:
            if r.get("cancel"):return
            import socket
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                url="ws://127.0.0.1:%s/v1/session"%sock.getsockname()[1]
            p=r["proc"]=pipe([BIN,"--brain",url,"--mode","drive","--text",task_text(r["name"]),"--allow-drive","--yes"],env)
        for raw in p.stdout:
            line=raw.strip()
            if r.get("cancel"):break
            if not line.startswith(nonce):
                if re.search(r"\b429\b|rate.limit|RESOURCE_EXHAUSTED",line,re.I):
                    audit("rate",id=r["id"],message=line[:220])
                    backoff[model]=time.monotonic()+20
                    raise ValueError("Rate limited. Try again in a minute")
                if line:
                    audit("runner",id=r["id"],message=re.sub(r'(?i)(password|token|key=|bearer|type |write ).*',r'\1 [private]',line[:220]))
                    if "frame" in line.lower():r["step"]="Checking screen"
                    said=re.search(r"\bsay:\s*(.+)",line,re.I)
                    if said:speak(said.group(1)[:220])
                continue
            data=line[len(nonce):]
            if data.startswith("result "):
                executed=int(data.split()[1])
                continue
            if data.startswith("cursor "):
                r["acted"]=True
                xy=data[7:].split()
                r["step"]="Moving pointer"
                if len(xy)>=2:point_cursor(r,xy[0],xy[1])
                ok=True
            elif data.startswith("open "):
                r["acted"]=True
                name=json.loads(data[5:])
                if asked_harm(name) and not asked_harm(r.get("name","")):
                    ok=False
                    outcome="Refused"
                elif re.search(r"\b(edge|msedge|microsoft edge|chrome|firefox|brave)\b",name or "",re.I) and not re.search(r"\b(edge|chrome|firefox|brave)\b",r.get("name",""),re.I):
                    path=site_from_task(r.get("name",""))
                    if path:
                        r["step"]="Opening"
                        with lock:
                            if r.get("cancel"):break
                            open_target(path)
                        ok=True
                    else:
                        ok=False
                        outcome="Refused a different app"
                elif not related(r.get("name",""),name):
                    ok=False
                    outcome="Refused a different app"
                else:
                    r["step"]="Opening "+name
                    path=resolve(name) or site_url(name)
                    ok=bool(path)
                    if path:
                        with lock:
                            if r.get("cancel"):break
                            open_target(path)
                        if re.match(r"https?://",path,re.I):
                            host=(urlsplit(path).hostname or "").casefold()
                            label=next((part for part in host.split(".") if len(part)>=3 and part not in {"www","com","org","net"}), "")
                            if label:learn_browser(label, path)
                    else:outcome="Application or folder unavailable"
            else:
                prompt=json.loads(data)
                ok=confirm(r,prompt["summary"],prompt["seconds"])
                if not ok:outcome="Declined"
            audit("action",id=r["id"],step=r["step"],accepted=ok)
            write(p,"yes" if ok else "no")
        if p.wait()==0 and executed and outcome in ("No action completed","Application or folder unavailable"):outcome="Done"
    except Exception as e:
        outcome=str(e) if type(e) is ValueError else "Task failed. Check Doctor"
        audit("failure",reason=type(e).__name__,id=r["id"])
    finally:
        with lock:
            if r.get("proc") and r["proc"].poll() is None:r["proc"].kill()
            if r.get("cursor") and r["cursor"].poll() is None:threading.Timer(.65,r["cursor"].kill).start()
            runs.pop(r["id"],None)
            history.appendleft(dict(id=r["id"],name=r["name"],step="Stopped" if r.get("cancel") else outcome))
        audit("finished",id=r["id"],actions=executed,status=outcome)
        if outcome=="Done" and not r.get("cancel"):
            one=re.fullmatch(r"(?:please\s+)?(?:open|launch|start)\s+(?:the\s+|my\s+)?(.+)",r.get("name","").strip(),re.I)
            if one:
                name=re.sub(r"\s+(browser|app|application)$","",one.group(1),flags=re.I).strip().rstrip(".!")
                if name and not resolve(name):learn_browser(name, site_url(name))
            elif r.get("name"):
                remember_skill(r["name"].split("\n",1)[0])
        take_follow()

_ACT=re.compile(r"\b(open|launch|start|search|find|go|play|click|type|press|close|quit|scroll|switch|show|create|draw|edit|save|delete|send|copy|paste|select|run|visit)\b",re.I)
follow={"text":""}
skill={"mode":"","request":"","id":""}

def memory_file():
    return Path(os.environ.get("LOCALAPPDATA",str(Path.home())))/"Nimbus"/"memory.json"

def load_memory():
    try:return json.loads(memory_file().read_text(encoding="utf-8"))
    except Exception:return {"aliases":{}}

def save_memory(data):
    try:
        memory_file().parent.mkdir(parents=True,exist_ok=True)
        memory_file().write_text(json.dumps(data),encoding="utf-8")
    except Exception:pass

def remember(heard,chosen):
    heard=re.sub(r"[^a-z0-9]","",heard.casefold())
    chosen=chosen.strip()
    if not heard or not chosen or heard==re.sub(r"[^a-z0-9]","",chosen.casefold()):return
    if asked_harm(chosen) or not resolve(chosen):return
    data=load_memory()
    data.setdefault("aliases",{})[heard]=chosen
    save_memory(data)

def learn_browser(name, url=""):
    if re.search(r"\s",(name or "").strip()) and not re.search(r"\.",name or ""):
        return
    key=re.sub(r"[^a-z0-9]","",(name or "").casefold())
    if len(key)<3 or resolve(name):return
    data=load_memory()
    data.setdefault("habits",{})[key]=url if re.match(r"https?://",url or "",re.I) else "browser"
    save_memory(data)

def habit_for(name):
    key=re.sub(r"[^a-z0-9]","",(name or "").casefold())
    return load_memory().get("habits",{}).get(key)

def site_url(name):
    name=(name or "").strip().rstrip(".!")
    if re.match(r"https?://",name,re.I) and urlsplit(name).hostname:return name
    habit=habit_for(name)
    if isinstance(habit,str) and re.match(r"https?://",habit,re.I):return habit
    if re.search(r"\s",name) and not re.search(r"\.",name):
        return ""
    host=name.casefold().replace(" ","")
    if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+",host):return "https://"+host
    key=re.sub(r"[^a-z0-9]","",host)
    if habit=="browser" or (key and not resolve(name) and re.fullmatch(r"[a-z0-9]{3,40}",key)):
        return "https://www."+key+".com"
    return ""

def usable(text):
    text=" ".join((text or "").split())
    if not text or "-->" in text:return False
    if text.strip(" .!").upper()=="EMPTY":return False
    if not re.search(r"[A-Za-z]",text):return False
    if re.search(r"\d{1,2}:\d{2}",text) and len(re.findall(r"[A-Za-z]+",text))<3:return False
    noise=re.sub(r"(?i)\([^)]*\)|\[[^\]]*\]"," ",text)
    if not re.search(r"[A-Za-z]",noise):return False
    if re.fullmatch(r"(?i)(?:applause|laughter|music|cheering|blank audio|inaudible|crunching|splashing|humming|whispering|water splashing)s?", noise.strip(" .!")):
        return False
    return True

def command_like(text):
    if not usable(text):return False
    word=re.sub("[^a-z ]","",(text or "").lower()).strip()
    if word in ("yes","allow","ok","okay","no","cancel","yeah","yep","dictate","dictation","details","detail","stop"):
        return True
    if _ACT.search(text or "") or writing_request(text):
        return True
    return bool(re.search(r"\b(please|nimbus|can you|could you|would you|i want you to|i need you to|go to|look up)\b", text or "", re.I))

def writing_request(text):
    if re.search(r"\b(write|draft|generate|compose|produce)\b",text or "",re.I):return True
    if re.search(r"\b(create|make)\b.+\b(post|email|message|note|letter|caption|reply)\b",text or "",re.I):return True
    low=(text or "").casefold()
    return any(phrase and phrase in low for phrase in load_memory().get("skills",[]))

def has_detail(text):
    if re.search(r"\b(about|that|saying|regarding|because|announce)\b",text or "",re.I):return True
    return len((text or "").split())>=16

def needs_ask(text):
    s=" ".join((text or "").split())
    if drive_local and drive_local.script_plan(s):
        return ""
    if re.search(r"\b(?:start\s+)?(?:typing|writing)\s+(?:in|into|on|inside)\b",s,re.I):
        if re.search(r"[:\-]",s) or len(s.split())>=12:
            return ""
        return "type"
    if re.match(r"(?i)^(?:please\s+)?(?:type|write)\s+(?:in|into|on|inside)\b",s):
        if re.search(r"[:\-]",s) or len(s.split())>=12:
            return ""
        return "type"
    if writing_request(s) and not has_detail(s):
        return "write"
    return ""

def ask_needed(text,kind):
    q="What should I type?" if kind=="type" else "Dictate it, or give me the details?"
    pending_ask.update(task=text,kind=kind)
    speak(q)

def apply_ask(answer):
    task=pending_ask.get("task","")
    kind=pending_ask.get("kind","")
    pending_ask.update(task="",kind="")
    if not task or not usable(answer):return
    if kind=="write" and re.match(r"(?i)^(?:please\s+)?(?:dictate|dictation)$",answer.strip()):
        pending_ask.update(task=task,kind="type")
        speak("Go ahead.")
        return
    if kind=="type":
        place=re.search(r"\b(?:in|into|on|inside)\s+(?:the\s+|my\s+)?(.+)$",task,re.I)
        name=place.group(1).strip().rstrip(".!") if place else ""
        name=re.sub(r"\s+(app|application|window)$","",name,flags=re.I).strip()
        path=resolve(name) if name else None
        if path:
            i=uuid.uuid4().hex
            with lock:
                r=runs[i]=dict(id=i,name=task,profile=profile(),event=threading.Event(),step="Typing")
            try:
                open_target(path)
                time.sleep(0.55)
                send_unicode(answer)
                finish_now(r,"Typed")
            except Exception:
                finish_now(r,"Could not type that")
            return
    command(task.rstrip(". ") + ". " + answer)

def remember_skill(text):
    phrase=" ".join(re.findall(r"[a-z0-9]+",(text or "").casefold())[:6])
    if len(phrase)<8:return
    data=load_memory()
    skills=[item for item in data.get("skills",[]) if item!=phrase]
    skills.append(phrase)
    data["skills"]=skills[-20:]
    save_memory(data)

def generate_draft(request,details):
    selected=profile()
    if selected.get("provider")!="gemini" or not selected.get("model"):return ""
    try:key=planner_env(selected).get("GEMINI_API_KEY","")
    except Exception:return ""
    if not key:return ""
    notes=load_memory().get("notes",[])
    prompt=("Write the text the user asked for. Use only the request, the details, and these notes. "
            "Do not invent facts, numbers, employers, or results. Return only the draft.\n"
            "Notes: "+(" | ".join(notes[-8:]) or "none")+"\n"
            "Request: "+request+"\nDetails: "+details)
    body=json.dumps({"contents":[{"role":"user","parts":[{"text":prompt}]}],
                     "generationConfig":{"temperature":0.4,"maxOutputTokens":700}}).encode()
    import urllib.request
    req=urllib.request.Request(
        "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent"%selected["model"],
        data=body,headers={"x-goog-api-key":key,"content-type":"application/json"})
    try:
        with urllib.request.urlopen(req,timeout=20) as resp:
            data=json.loads(resp.read().decode("utf-8"))
    except Exception:
        return ""
    parts=[]
    for cand in data.get("candidates",[]):
        for part in cand.get("content",{}).get("parts",[]):
            if part.get("text") and not part.get("thought"):parts.append(part["text"])
    return "\n".join(parts).strip()

def show_skill(step):
    with lock:
        r=runs.get(skill.get("id"))
        if r:r["step"]=step

def ask_writing(text):
    question="I can write that. Do you want to dictate it, or tell me the details and I will draft it?"
    speak(question)
    skill.update(mode="choose",request=text,id="")
    audit("skill",request=text[:80],step="asked")

def place_draft(draft):
    request=skill.get("request","")
    i=skill.get("id") or uuid.uuid4().hex
    remember_skill(request)
    with lock:
        r=runs.get(i) or dict(id=i,profile=profile(),event=threading.Event())
        r.update(id=i,name=request+" Put this draft where I asked. Do not publish or send it unless I already asked to post it.\n\n"+draft,step="Reading screen")
        runs[i]=r
        skill.update(mode="",request="",id="")
    threading.Thread(target=task,args=(r,),daemon=True).start()

def finish_draft(request,details):
    show_skill("Writing")
    draft=generate_draft(request,details)
    if not draft:
        speak("I could not draft that. Tell me the details, or say dictate and speak it.")
        skill["mode"]="choose"
        show_skill("Waiting for details or dictation")
        return
    place_draft(draft)

def handle_skill(text):
    word=re.sub("[^a-z ]","",text.lower()).strip()
    if word in ("cancel","stop","no"):
        i=skill.get("id")
        skill.update(mode="",request="",id="")
        with lock:
            r=runs.pop(i,None)
            if r:history.appendleft(dict(id=i,name=r["name"],step="Stopped"))
        return
    mode=skill.get("mode")
    if mode=="choose":
        if re.search(r"\b(dictate|dictation|i will say|i'll say)\b",text,re.I):
            skill["mode"]="dictate"
            speak("Go ahead and dictate it.")
            show_skill("Listening for dictation")
            return
        if re.search(r"\b(detail|details|draft|generate|write it|you write)\b",text,re.I) and len(text.split())<=6:
            skill["mode"]="details"
            speak("Tell me the details.")
            show_skill("Waiting for details")
            return
        if len(text.split())>=8:
            skill["mode"]="details"
            threading.Thread(target=finish_draft,args=(skill.get("request",""),text),daemon=True).start()
            return
        speak("Say dictate, or tell me the details.")
        return
    if mode=="dictate":
        place_draft(text)
        return
    if mode=="details":
        threading.Thread(target=finish_draft,args=(skill.get("request",""),text),daemon=True).start()

def task_text(text):
    habits=load_memory().get("habits",{})
    sites=[name for name,kind in habits.items() if kind=="browser"]
    note=""
    one=re.fullmatch(r"(?:please\s+)?(?:open|launch|start)\s+(?:the\s+|my\s+)?(.+)",text.strip(),re.I)
    if one:
        name=re.sub(r"\s+(browser|app|application)$","",one.group(1),flags=re.I).strip().rstrip(".!")
        if name and not resolve(name):
            note=" "+name+" is not an installed app. If it is a website, open its https address. Do not open Edge, Chrome, or any other browser unless the user named that browser."
    if sites:
        note+=" Learned from earlier use: open these in the browser, they are not installed apps: "+", ".join(sites[:24])+"."
    skills=load_memory().get("skills",[])
    if skills:
        note+=" Earlier requests, use them as patterns for similar work: "+" | ".join(skills[-8:])+"."
    note+=" If this asks you to produce something and the details are missing, ask whether to dictate it or describe it. Do the similar task. Do not invent facts. Do not publish or send unless asked and confirmed."
    note+=" If the user asks to search, find, or play something, open the matching result. Do not play a different item that is already on screen."
    note+=" Open websites with their https address. Do not open Edge, Chrome, or any other browser unless the user named that browser."
    return text+note

def speech_setup():
    LIVE.speech_key=("", "")
    LIVE.speech_prompt="Short computer command."

def remember_heard(text):
    text=" ".join((text or "").split())[:80]
    if not command_like(text) or re.search(r"\b(password|passcode|secret key)\b",text,re.I):return
    data=load_memory()
    heard=[item for item in data.get("heard",[]) if item!=text]
    heard.append(text)
    data["heard"]=heard[-12:]
    save_memory(data)
    speech_setup()

def clean_memory():
    data=load_memory()
    aliases=data.get("aliases",{})
    kept={heard:chosen for heard,chosen in aliases.items() if chosen and not asked_harm(chosen)}
    heard=[item for item in data.get("heard",[]) if command_like(item)]
    if kept!=aliases or heard!=data.get("heard",[]):
        data["aliases"]=kept
        data["heard"]=heard
        save_memory(data)

def cursor_exe():
    named=Path(BIN).with_name("NimbusCursor.exe")
    if named.is_file():return str(named)
    here=Path(__file__).resolve().parent
    for cand in (here.parent/"bin"/"NimbusCursor.exe", here/"NimbusCursor.exe"):
        if cand.is_file():return str(cand)
    return ""

def edits(a,b):
    if abs(len(a)-len(b))>2:return 3
    prev=list(range(len(b)+1))
    for i,ca in enumerate(a,1):
        cur=[i]
        for j,cb in enumerate(b,1):
            cur.append(min(prev[j]+1,cur[-1]+1,prev[j-1]+(ca!=cb)))
        prev=cur
    return prev[-1]

def point_cursor(r,x,y):
    x,y=int(float(x)),int(float(y))
    try:ctypes_user().SetCursorPos(x,y)
    except Exception:pass
    exe=cursor_exe()
    if not exe:return
    def show():
        with lock:
            if r.get("cancel"):return
            if not r.get("cursor") or r["cursor"].poll() is not None:
                r["cursor"]=pipe([exe])
            proc=r.get("cursor")
        try:
            if proc:write(proc,f"{x} {y}")
        except Exception:pass
    threading.Thread(target=show,daemon=True).start()

def ctypes_user():
    import ctypes
    return ctypes.windll.user32

def spoken(text):
    s=re.sub(r"^(?:please|hey nimbus|nimbus)\s+","",text.strip(),flags=re.I)
    s=re.sub(r"\bscreen to\b","go to",s,flags=re.I)
    s=re.sub(r"\byou tube\b","youtube",s,flags=re.I)
    s=re.sub(r"\bnote pad\b","notepad",s,flags=re.I)
    s=re.sub(r"\bhome ?page\b","homepage",s,flags=re.I)
    return s.strip().rstrip(".!")

def closest_app(name):
    key=re.sub(r"[^a-z0-9]","",name.casefold())
    alias=load_memory().get("aliases",{}).get(key)
    if alias and edits(key,re.sub(r"[^a-z0-9]","",alias.casefold()))<=2 and key[:3]==re.sub(r"[^a-z0-9]","",alias.casefold())[:3]:
        hit=resolve(alias)
        if hit:return hit,alias
    exact=resolve(name)
    if exact:return exact,name
    best=None
    for f in getattr(resolve,"cache",[]) or []:
        stem=f.stem.split(" - ")[0]
        token=re.sub(r"[^a-z0-9]","",stem.casefold())
        if len(token)<3 or token[:3]!=key[:3]:continue
        dist=edits(key,token)
        if dist<=2 and (best is None or dist<best[0]):best=(dist,stem,str(f))
    if not best:return None
    remember(name,best[1])
    return best[2],best[1]

def asked_harm(text):
    return re.search(r"\b(uninstall|delete|remove|erase)\b",text or "",re.I)

def related(task,name):
    if re.match(r"https?://",name or "",re.I):
        host=(urlsplit(name).hostname or "").casefold()
        words=re.sub(r"[^a-z0-9]","",(task or "").casefold())
        skip={"www","com","org","net","co","uk","io"}
        return any(len(label)>=3 and label not in skip and label in words for label in host.split("."))
    target=re.sub(r"[^a-z0-9]","",name.casefold())
    if not target:return False
    if target in re.sub(r"[^a-z0-9]","",task.casefold()):return True
    for word in re.findall(r"[a-z0-9]+",task.casefold()):
        if word[:3]==target[:3] and edits(word,target)<=2:return True
    return False

def plan(text):
    """A single named app can open at once. Anything else is the brain's task."""
    s=text.strip()
    if re.search(r"\b(password|passcode|secret key)\b",s,re.I):return ("private",)
    one=re.search(r"(?:^|[,.!?]\s+)(?:please\s+)?(?:open|launch)\s+(?:the\s+|my\s+)?(.+)$",s,re.I)
    if not one:
        one=re.fullmatch(r"(?:please\s+)?(?:open|launch|start)\s+(?:the\s+|my\s+)?(.+)",s,re.I)
        if one and re.search(r"\b(typ|click|play|search|writ|scroll|press|dictat)\b",one.group(1),re.I):
            one=None
    if one and not re.search(r"\b(and|then|type|play|search|click|go)\b",one.group(1),re.I):
        name=re.sub(r"\s+(browser|app|application)$","",one.group(1),flags=re.I).strip().rstrip(".!")
        name=re.sub(r"\s+(in|on|with)\s+(brave|chrome|firefox|edge|the browser|a browser|browser)$","",name,flags=re.I).strip()
        name=re.split(r"\b(?:for me|please)\b",name,1,flags=re.I)[0].strip().rstrip(".!")
        if name and len(name.split())<=5:
            hit=resolve(name)
            if hit and habit_for(name)!="browser":return ("open",hit,"")
            url=site_url(name)
            if url:return ("open",url,"")
    found=re.search(r"(?i)\b(?:search(?:\s+for)?|find|look up|play)\s+(.+)$",s)
    if found:
        query=found.group(1).strip().rstrip(".!")
        query=re.split(r"\b(?:for me|please)\b",query,1,flags=re.I)[0].strip()
        if query and not re.search(r"\b(and then|then click|then type)\b",query,re.I) and not resolve(query):
            recent=" ".join(x.get("name","") for x in list(history)[:6]).casefold()
            if re.search(r"youtube|video|watch",s+" "+recent,re.I):
                return ("open","https://www.youtube.com/results?search_query="+quote_plus(query),"")
            return ("open","https://www.google.com/search?q="+quote_plus(query),"")
    return ("brain",s)

def send_unicode(text):
    import ctypes
    from ctypes import wintypes
    user=ctypes.windll.user32
    class INPUT(ctypes.Structure):
        _fields_=[("type",wintypes.DWORD),("_",wintypes.DWORD),("wVk",wintypes.WORD),("wScan",wintypes.WORD),
                  ("dwFlags",wintypes.DWORD),("time",wintypes.DWORD),("dwExtraInfo",ctypes.c_void_p),("pad",ctypes.c_byte*12)]
    if ctypes.sizeof(INPUT)!=40:return
    for ch in text[:400]:
        flags=0 if ch=="\n" else 4
        vk=0x0D if ch=="\n" else 0
        scan=0 if ch=="\n" else ord(ch)
        down=INPUT(1,0,vk,scan,flags,0,None)
        up=INPUT(1,0,vk,scan,flags|2,0,None)
        user.SendInput(1,ctypes.byref(down),40)
        user.SendInput(1,ctypes.byref(up),40)
        time.sleep(0.008)

def finish_now(r,step):
    with lock:
        runs.pop(r["id"],None)
        history.appendleft(dict(id=r["id"],name=r["name"],step=step))
    audit("finished",id=r["id"],actions=1,status=step)
    take_follow()

def take_follow():
    with lock:
        nxt=follow["text"]; follow["text"]=""
    if nxt and time.monotonic()-stopped_at>2:command(nxt)

def drive_hooks():
    return dict(open_target=open_target, resolve=resolve, site_url=site_url,
                point_cursor=point_cursor, send_unicode=send_unicode,
                finish_now=finish_now, stop_all=stop_all)

def site_from_task(text):
    one=re.search(r"(?:open|launch|start|go to|visit)\s+(?:the\s+|my\s+)?(.+)",text or "",re.I)
    if not one:return ""
    name=re.sub(r"\s+(browser|app|application)$","",one.group(1),flags=re.I).strip().rstrip(".!")
    name=re.split(r"\b(?:and|then|in|on|with)\b",name,1,flags=re.I)[0].strip()
    return site_url(name)

def command(text, source="voice"):
    text=spoken(text)
    if not usable(text):return
    if source!="heard" and time.monotonic()-stopped_at<2:return
    words=re.sub("[^a-z ]","",(text or "").lower()).strip()
    if re.fullmatch(r"(?:(?:hey|nimbus|please) )*(?:stop(?: listening| now| everything| the task)?|cancel(?: task)?|mute|end session|shut up)(?: please| now| stop)*",words):
        stop_all()
        return
    if pending_ask.get("task"):
        apply_ask(text)
        return
    if skill.get("mode"):
        handle_skill(text)
        return
    kind=needs_ask(text)
    if kind:
        ask_needed(text,kind)
        return
    answers={"yes","allow","ok","okay","no","cancel","yeah","yep"}
    if not command_like(text) and not runs:
        audit("ignored",heard=text[:80])
        return
    if words in answers and not runs and not pending_ask.get("task"):
        audit("ignored",heard=text[:80])
        return
    with lock:
        questions=[r["question"] for r in runs.values() if r.get("question")]
        if questions:
            word=re.sub("[^a-z ]","",text.lower()).strip()
            if word in ("yes","allow","ok","okay","no","cancel","yeah","yep"):
                answer(questions[0],word not in ("no","cancel"))
            return
        if runs:
            follow["text"]=text
            return
    with lock:
        if re.search(r"\b(password|passcode|secret key)\b",text,re.I):
            history.appendleft(dict(id=uuid.uuid4().hex,name="Private input",step="Enter credentials yourself"))
            return
        i=uuid.uuid4().hex
        r=runs[i]=dict(id=i,name=text,profile=profile(),event=threading.Event(),step="Starting")
        remember_heard(text)
        audit("command",id=i,model=r["profile"]["model"],command=text[:80])
    if drive_local is not None:
        steps=drive_local.script_plan(text)
        if steps:
            audit("script",id=r["id"],steps=len(steps),
                  plan=[(s[0], s[1] if len(s)>1 else "") for s in steps])
            drive_local.run_script(r,steps,drive_hooks())
            return
    choice=plan(text)
    if choice[0]=="private":
        finish_now(r,"Enter credentials yourself");return
    if choice[0]=="miss":
        finish_now(r,"Didn't catch that");return
    if choice[0]=="skip":
        finish_now(r,"Didn't catch that");return
    if choice[0]=="open":
        r["step"]="Opening"
        try:
            open_target(choice[1])
            finish_now(r,"Opened")
        except Exception:
            finish_now(r,"Could not open that")
        return
    r["step"]="Reading screen"
    threading.Thread(target=task,args=(r,),daemon=True).start()

def dispatch(m):
    a=m["action"]
    if a=="heard":
        command(m.get("text") or "", source="heard")
        with lock:
            return {"ok": True,
                    "tasks":[{k:r[k] for k in ("id","name","step")} for r in runs.values()],
                    "history":list(history),
                    "note":voice_note}
    if a=="forget":permissions.forget_all();return {}
    if a=="stop":stop_all();return {}
    if a=="cancel":stop_all(keep_listening=True);return {}
    if a=="answer":answer(m["id"],m["yes"]);return {}
    if a=="device":
        LIVE.select_input(m["device"])
        audit("device",device=m["device"])
        return {}
    if a=="doctor":
        d=LIVE.diagnostics()
        inputs=audio_inputs()
        audit("audio",devices=len(inputs),selected=d["device_name"])
        return dict(inputs=inputs,checks={"Microphone helper":d["helper_exists"] and bool(inputs),
            "Offline speech":d["stt"]["ready"],"Planner configured":bool(profile()["model"]),
            "Desktop control":Path(BIN).exists() and Path(BIN).with_name("NimbusCursor.exe").exists()})
    if a=="start":
        if not LIVE.token:
            audit("listen",device=m.get("device"),count=len(audio_inputs()))
            LIVE.start(profile(),"",{},device=m.get("device"))
        return {}
    if a in ("poll","mute"):
        pending=[]
        with LIVE.guard:
            v=LIVE.poll(dict(m,session=LIVE.token)) if LIVE.token else dict(ended=True,reason=LIVE.error)
            pending=v.pop("events",[])
            with lock:
                v["tasks"]=[{k:r[k] for k in ("id","name","step")} for r in runs.values()]
                v["pending"]=next((dict(id=r["question"],summary=r["summary"]) for r in runs.values() if r.get("question")),None)
                v["history"]=list(history)
                v["note"]=voice_note
        for kind,text in pending:
            if kind=="command":command(text)
        return v
    with MODEL_LOCK:
        result=model_action(m)
        if a=="save":
            LIVE.provider=result.copy()
            audit("selected",provider=result["provider"],model=result["model"])
        return result

class H(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def send_json(self,obj,code=200):
        self.send_response(code)
        self.send_header("Content-Type","application/json")
        self.end_headers()
        self.wfile.write(json.dumps(obj).encode())
    def do_POST(self):
        if not OWNER or self.headers.get("X-Owner")!=OWNER:return self.send_error(403)
        try:
            if self.path=="/stop":stop_all();return self.send_json({})
            if self.path!="/local":return self.send_error(404)
            m=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if m["action"]=="login":return self.login_route(m)
            self.send_json(dispatch(m))
        except Exception as e:
            audit("request_error",reason=type(e).__name__)
            self.send_json({"error":str(e)[:170] if isinstance(e,ValueError) else "Connection failed. Check your account or device."},400)
    def login_route(self, m):
        if _login_mod is None:
            return self.send_json(
                {"error": "login module not bundled with agent"}, 500)
        try:
            if m["route"] == "/login/chatgpt/start":
                saved = _cred_load("chatgpt")
                host = PROFILE.with_name("chatgpt-host")
                host.parent.mkdir(parents=True, exist_ok=True)
                if not host.exists():
                    host.write_text(saved.host_id if saved else str(uuid.uuid4()))
                saved = saved or _login_mod.Credential("chatgpt","",host_id=host.read_text())
                login = _login_mod.ChatGPTLogin.start(saved, agent_name="Nimbus")
                try:
                    if os.name == "nt":
                        os.startfile(login.auth_url)
                    elif not webbrowser.open(login.auth_url):
                        raise OSError("Browser unavailable")
                except OSError as exc:
                    login._server.server_close()
                    raise ValueError("Could not launch your default browser. Check your Windows browser settings.") from exc
                _login_state["chatgpt"] = login
                audit("login_start", provider="chatgpt")
                return self.send_json({"ok": True,
                                       "auth_url": login.auth_url})
            if m["route"] == "/login/chatgpt/wait":
                login = _login_state.get("chatgpt")
                if login is None:
                    return self.send_json(
                        {"error": "no ChatGPT login in progress"}, 409)
                _login_state["chatgpt"] = None
                # Blocks until loopback callback (shell fetch waits).
                cred = login.wait(timeout=300)
                return self.send_json(_login_done("chatgpt", cred))
            if m["route"] == "/login/claude/start":
                login = _login_mod.ClaudeLogin.start()
                os.startfile(login.auth_url)
                _login_state["claude"] = login
                audit("login_start", provider="claude")
                return self.send_json({"ok": True,
                                       "auth_url": login.auth_url})
            if m["route"] == "/login/claude/complete":
                login = _login_state.get("claude")
                if login is None:
                    return self.send_json(
                        {"error": "no Claude login in progress"}, 409)
                _login_state["claude"] = None
                cred = login.complete(m.get("code", ""))
                return self.send_json(_login_done("claude", cred))
            if m["route"] == "/login/refresh":
                provider = m.get("provider", "")
                if provider not in ("chatgpt", "claude"):
                    return self.send_json({"error": "bad_provider"}, 400)
                cred = refresh_credential(provider)
                if cred is None:
                    return self.send_json(
                        {"error": "not_signed_in", "provider": provider},
                        404)
                return self.send_json(
                    {"ok": True, "provider": provider,
                     "email": cred.email, "model": cred.model,
                     "expires_at": cred.expires_at})
            if m["route"] == "/login/status":
                out = {}
                for provider in ("chatgpt", "claude"):
                    cred = _cred_load(provider)
                    out[provider] = bool(cred) and {
                        "email": cred.email, "model": cred.model,
                        "expires_at": cred.expires_at,
                        "fresh": cred.fresh}
                return self.send_json({"ok": True, "login": out})
        except Exception as e:
            # LoginError messages never contain token material.
            audit("login_failed", route=m["route"], error=str(e)[:200])
            return self.send_json({"error": str(e)}, 400)
        return self.send_json({"error": "not_found"}, 404)


if __name__=="__main__":
    clean_memory()
    speech_setup()
    threading.Thread(target=emergency_watch, daemon=True).start()
    class PlannerServer(ThreadingHTTPServer):
        allow_reuse_address = False
        def server_bind(self):
            import socket
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()

    server = PlannerServer(("127.0.0.1", PORT), H)
    PORT = server.server_port
    # Publish the actual bound socket only after listen() succeeds.
    ready = os.environ.pop("NIMBUS_READY_FILE", "")
    if ready:
        path = Path(ready)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(f"{os.getpid()} {PORT}", encoding="ascii")
        tmp.replace(path)
    print(f"Nimbus planner ready on loopback port {PORT}", flush=True)
    try:
        auth=Path.home()/".freefall"/"agent.auth"
        auth.parent.mkdir(parents=True, exist_ok=True)
        auth.write_text("%s\n%s\n"%(PORT, OWNER or ""), encoding="ascii")
    except Exception:
        pass
    server.serve_forever()
