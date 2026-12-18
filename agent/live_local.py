"""Local microphone and screen session. Only reachable from the owner IPC path."""
import base64
from collections import deque
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import urlencode
try:
    import stt_local
except ImportError:
    stt_local=None

# Fixed HTTPS origins and fixed Windows application paths only.
SITES = {"youtube":"https://www.youtube.com/", "google":"https://www.google.com/",
         "gmail":"https://mail.google.com/", "wikipedia":"https://www.wikipedia.org/",
         "github":"https://github.com/", "browser":"https://www.google.com/"}
APPS = {"calculator":"System32/calc.exe","notepad":"System32/notepad.exe",
        "file explorer":"explorer.exe","paint":"System32/mspaint.exe"}

def shortcut(text):
    text = " ".join(text.strip().split()).rstrip(".!?")
    text = re.sub(r"^please +","",text,flags=re.I)
    match = re.fullmatch(r"(?:open|start|launch|fire up|go to) (?:my |the |default )?([a-z ]+?)(?:\.com)?",text,re.I)
    if match:
        name = match[1].lower().replace("you tube","youtube")
        if name in SITES:
            return ("url",SITES[name],name.title())
        if name in APPS:
            return ("app",str(Path(os.environ["SystemRoot"])/APPS[name]),name.title())
        if name=="settings":
            return ("url","ms-settings:","Settings")
    match = re.fullmatch(r"(?:(?:open|go to|launch) )?(you ?tube|google)(?:\.com)?(?:,? (?:and |then )?(?:search|look up|find)(?: for)?) (.+)", text, re.I)
    if not match:
        match = re.fullmatch(r"(?:search|look up|find)(?: for)? (.+) on (you ?tube|google)",text,re.I)
        if match:
            query,site = match.groups()
        elif re.fullmatch(r"google (.+)",text,re.I):
            site,query="google",text[7:]
        else:
            return None
    else:
        site,query=match.groups()
    if not query.strip() or len(query)>500 or re.search(r"\b(?:and then|then|and (?:play|send|click|open|buy|delete|close|download))\b",query,re.I):
        return None
    if site.lower()=="google":
        return ("url",SITES["google"]+"search?"+urlencode({"q":query}),"Google search")
    return ("url",SITES["youtube"]+"results?"+urlencode({"search_query":query}),"YouTube search")


def launch(item):
    kind, target, title = item
    if kind=="url":
        os.startfile(target)
    else:
        subprocess.Popen([target])
    return {"ok":True,"instant":True,"note":title+" · opened by Windows"}


class Live:
    def __init__(self, folder):
        self.folder=Path(folder)
        self.guard=threading.RLock()
        self.children={}
        self.token=""
        self.error=""
        self.frame=None
        self.events=deque(maxlen=12)
        self.ready=False
        self.level=0
        self.partial=""
        self.provider=None
        self.target=None
        self.diag={"helper_path":"","spawn_error":"","recognizer":"",
                   "last_error":"","state":"idle","level_at":0,
                   "searched":[]}
        self.brain={}
        self.frames=0
        self.mode="local"  # call = utterances to Muse via relay
        self.call_state="idle"  # listening|thinking|speaking
        self.voice_outbox=deque(maxlen=4)
        self._partial_busy=False
        self._speak_proc=None

    def spawn(self,name,args,env=None):
        proc=subprocess.Popen(args,stdout=subprocess.PIPE if name!="brain" else subprocess.DEVNULL,
            stderr=subprocess.PIPE if name=="mic" else subprocess.DEVNULL,
            stdin=subprocess.PIPE,env=env,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        self.children[name]=proc
        return proc

    def stop(self,error=""):
        with self.guard:
            self.token=""
            self.error=error
            self.ready=False
            self.frame=None
            self.frames=0
            self.events.clear()
            self.level=0
            self.partial=""
            self.brain={}
            for proc in self.children.values():
                if proc.poll() is None:
                    proc.terminate()
            self.children.clear()

    def start(self,profile,target,env,mode=None):
        with self.guard:
            self.stop()
            self.provider=profile.copy()
            self.mode=mode or ("call" if profile.get("provider")=="muse" else "local")
            self.call_state="listening"
            if stt_local: stt_local.ensure_async(self._voice_log)
            self.target=target or ""
            self.token=secrets.token_hex(24)
            self.expires=time.monotonic()+1800
            self.last=time.monotonic()
            try:
                self.microphone()
                screen=self.spawn("screen",[self.folder/"nimbus-screen.exe"]+([target] if target else []))
                threading.Thread(target=self.capture,args=(screen,),daemon=True).start()
                # Keep an authenticated, loopback-only brain warm between turns.
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1",0))
                    port=sock.getsockname()[1]
                self.brain={"FREEFALL_OWNER_TOKEN":secrets.token_hex(32),
                            "FREEFALL_OWNER_BRAIN":f"ws://127.0.0.1:{port}/v1/session"}
                self.spawn("brain",[sys.executable,"-I","-B","-m","freefall.cli","serve",
                    "--host","127.0.0.1","--port",str(port),"--only-named-hosted"],
                    {**os.environ,**env,**self.brain,"FREEFALL_EXIT_WITH_APP":"1"})
                threading.Thread(target=self.watch,args=(self.token,),daemon=True).start()
                return {"token":self.token}
            except Exception:
                self.stop()
                raise

    def watch(self,token):
        while True:
            time.sleep(.5)
            with self.guard:
                if self.token!=token: return
                if time.monotonic()>self.expires or time.monotonic()-self.last>8:
                    self.stop("Session ended")
                    return

    def helper_candidates(self):
        here=Path(__file__).resolve().parent
        raw=[os.environ.get("NIMBUS_VOICE_EXE",""),
             self.folder/"NimbusVoice.exe",          # bin/ (BIN parent)
             self.folder.parent/"agent"/"NimbusVoice.exe",
             self.folder/"agent"/"NimbusVoice.exe",
             here/"NimbusVoice.exe",                  # agent/ script dir
             here.parent/"bin"/"NimbusVoice.exe",
             here.parent/"NimbusVoice.exe"]
        out=[]
        for c in raw:
            if c and str(c) not in out: out.append(str(c))
        return out

    def diagnostics(self):
        cands=self.helper_candidates()
        found=next((c for c in cands if Path(c).exists()),"")
        return {**self.diag,"helper_path":found or self.diag["helper_path"],
                "helper_exists":bool(found),"searched":cands,
                "listening":self.ready,"level":self.level,
                "log_file":str(Path.home()/".freefall"/"logs"/"voice.log"),
                "mode":self.mode,"call_state":self.call_state,
                "stt":stt_local.status() if stt_local else {"ready":False}}

    def _voice_log(self,line):
        try:
            p=Path.home()/".freefall"/"logs"; p.mkdir(parents=True,exist_ok=True)
            with open(p/"voice.log","a",encoding="utf8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ")+line+"\n")
        except OSError: pass

    def microphone(self):
        cands=self.helper_candidates()
        exe=next((Path(c) for c in cands if Path(c).exists()),None)
        self.diag["searched"]=cands
        if exe is None:
            self.diag.update(state="missing",spawn_error=
                "NimbusVoice.exe not found; searched: "+", ".join(cands))
            self._voice_log(self.diag["spawn_error"])
            raise RuntimeError(self.diag["spawn_error"]+
                ". Rebuild with assemble.py.")
        self.diag.update(helper_path=str(exe),spawn_error="",state="spawning")
        device=os.environ.get("NIMBUS_MIC_DEVICE","")
        if stt_local and os.environ.get("NIMBUS_STT","whisper")!="system":
            try:
                proc=self.spawn("mic",[str(exe),"--pcm"])
                self._voice_log(f"spawned pcm {exe} pid={proc.pid} mode={self.mode}")
                threading.Thread(target=self.listen_pcm,args=(proc,),daemon=True).start()
                threading.Thread(target=self._stderr,args=(proc,),daemon=True).start()
                return
            except OSError as e:
                self._voice_log("pcm spawn failed, dictation fallback: "+repr(e))
        try:
            proc=self.spawn("mic",[str(exe)]+([device] if device else []))
        except OSError as e:
            self.diag.update(state="spawn_failed",spawn_error=repr(e))
            self._voice_log("spawn failed: "+repr(e)); raise
        self._voice_log(f"spawned {exe} pid={proc.pid} device={device or 'default'}")
        threading.Thread(target=self.listen,args=(proc,),daemon=True).start()
        threading.Thread(target=self._stderr,args=(proc,),daemon=True).start()

    def _stderr(self,proc):
        for raw in proc.stderr:
            line=raw.decode("utf8","replace").strip()
            if line:
                self._voice_log("stderr: "+line)
                with self.guard: self.diag["last_error"]=line

    def listen(self,proc):
        for raw in proc.stdout:
            line=raw.decode("utf8","replace").strip()
            if line and not line.startswith("level "):
                self._voice_log("helper: "+line)
            kind,_,value=line.partition(" ")
            with self.guard:
                if kind=="state":
                    self.diag["recognizer"]=value; self.diag["state"]="ready"
                if kind=="error":
                    self.diag["last_error"]=value; self.diag["state"]="error"
                if self.children.get("mic") is not proc: return
                if kind=="error":
                    self.stop(value)
                    return
                if kind=="ready": self.ready=True
                if kind=="level":
                    self.level=int(value); self.diag["level_at"]=time.time()
                if kind=="partial": self.partial=value
                if kind in ("command","unclear"):
                    self.partial=""
                    self.events.append([kind,value])
        with self.guard:
            if self.children.get("mic") is proc: self.stop("Microphone stopped")

    def listen_pcm(self,proc):
        vad=stt_local.Vad()
        while True:
            frame=proc.stdout.read(640)
            if not frame: break
            utt=vad.feed(frame)
            with self.guard:
                if self.children.get("mic") is not proc: return
                self.ready=True; self.level=vad.level
                self.diag["level_at"]=time.time()
                self.diag["recognizer"]="call-muse" if self.mode=="call" else "whisper.cpp"
                self.diag["state"]="ready"
            if vad.in_speech and self.mode=="local" and not self._partial_busy \
                    and len(vad.current())>16000*2:
                self._partial_busy=True
                threading.Thread(target=self._partial,args=(vad.current(),),daemon=True).start()
            if utt:
                threading.Thread(target=self._utterance,args=(utt,),daemon=True).start()
        with self.guard:
            if self.children.get("mic") is proc: self.stop("Microphone stopped")

    def _partial(self,pcm):
        try:
            text,_=stt_local.transcribe(pcm)
            with self.guard: self.partial=text
        except Exception as e:
            self._voice_log("partial stt: "+repr(e))
        finally: self._partial_busy=False

    def _utterance(self,pcm):
        # Barge-in: user speaking stops Muse TTS immediately.
        if self._speak_proc and self._speak_proc.poll() is None:
            self._speak_proc.terminate(); self._voice_log("barge-in: TTS stopped")
        secs=len(pcm)/32000
        if self.mode=="call":
            # Local commands never wait for the relay.
            try:
                text,_ms=stt_local.transcribe(pcm)
                low=(text or "").lower()
                if text and (("setting" in low and len(low.split())<=5)
                        or low.strip(" .!?") in ("stop","open history","history")):
                    with self.guard:
                        self.partial=""; self.events.append(["command",text])
                    self._voice_log(f"local command: {text!r}")
                    return
            except Exception as e:
                self._voice_log("local command check: "+repr(e))
            item={"type":"voice_utterance","id":secrets.token_hex(8),
                  "format":"wav","rate":16000,"duration_ms":int(secs*1000),
                  "audio_b64":base64.b64encode(stt_local.wav_bytes(pcm)).decode()}
            with self.guard:
                self.voice_outbox.append(item); self.call_state="thinking"
                self.partial=""; self.events.append(["heard","(sent to Muse)"])
            self._voice_log(f"utterance {secs:.1f}s -> Muse via relay")
            return
        try:
            text,ms=stt_local.transcribe(pcm)
            self._voice_log(f"whisper {secs:.1f}s in {ms}ms: {text!r}")
            with self.guard:
                self.partial=""
                if text: self.events.append(["command",text])
                else: self.events.append(["unclear","(heard nothing clear)"])
        except Exception as e:
            self._voice_log("whisper failed: "+repr(e))
            with self.guard:
                self.events.append(["unclear","Speech model not ready: "+
                    str(stt_local.status().get("status",""))])

    def voice_next(self):
        with self.guard:
            return self.voice_outbox.popleft() if self.voice_outbox else None

    def voice_reply(self,text):
        with self.guard:
            self.call_state="speaking"
            self.events.append(["muse",text])
        self._voice_log("muse reply: "+text[:200])
        exe=next((c for c in self.helper_candidates() if Path(c).exists()),None)
        if exe and text:
            def speak():
                try:
                    self._speak_proc=subprocess.Popen([exe,"--speak",text[:600]],
                        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                    self._speak_proc.wait(timeout=60)
                except Exception as e: self._voice_log("tts: "+repr(e))
                with self.guard: self.call_state="listening"
            threading.Thread(target=speak,daemon=True).start()
        else:
            with self.guard: self.call_state="listening"
        return {"ok":True}

    def capture(self,proc):
        while True:
            size=int.from_bytes(proc.stdout.read(4),"little")
            if not 0<size<=16*1024*1024: break
            frame=proc.stdout.read(size)
            if len(frame)!=size: break
            with self.guard:
                if self.children.get("screen") is not proc: return
                self.frames+=1
                self.frame=frame
        with self.guard:
            if self.children.get("screen") is proc:
                self.stop("Screen capture stopped. Check your display or private app.")

    def note(self,line):
        self._voice_log(line)

    def voice_test(self):
        """Settings test: spawn ONLY the mic helper (no screen/brain),
        report helper path/state/level/last error. Auto-stops in 15s."""
        with self.guard:
            self._voice_log("voice_test requested")
            if stt_local: stt_local.ensure_async(self._voice_log)
            if self.token:
                return {**self.diagnostics(),"note":"Live already running"}
            proc=self.children.get("mic")
            if not proc or proc.poll() is not None:
                self.microphone()
                threading.Timer(15,self._test_stop).start()
            return self.diagnostics()

    def _test_stop(self):
        with self.guard:
            if self.token: return
            proc=self.children.pop("mic",None)
            if proc and proc.poll() is None: proc.terminate()
            self.ready=False; self.level=0; self.diag["state"]="idle"

    def valid(self,m,selected):
        with self.guard:
            return bool(self.token and m.get("session")==self.token and selected==self.provider
                        and (m.get("private") or "")==self.target and time.monotonic()<self.expires)

    def poll(self,m):
        with self.guard:
            if not self.token or m.get("session")!=self.token:
                return {"ended":True,"reason":self.error or "Session ended"}
            self.last=time.monotonic()
            if m.get("action")=="mute":
                proc=self.children.pop("mic",None)
                if proc:
                    proc.terminate()
                    self.ready=False
                    self.level=0
                    self.partial=""
                    self.events.clear()
                else: self.microphone()
            preview=base64.b64encode(self.frame).decode() if self.frame and m.get("preview") else ""
            result={"listening":self.ready,"muted":"mic" not in self.children,"level":self.level,
                "voice_diag":self.diagnostics(),
                "frames":self.frames,"preview":preview,"partial":self.partial,"events":list(self.events),
                "mode":self.mode,"call_state":self.call_state}
            self.events.clear()
            return result

    def warm(self):
        with self.guard:
            proc=self.children.get("brain")
            if not proc or proc.poll() is not None: return {}
            port=int(self.brain["FREEFALL_OWNER_BRAIN"].split(":")[-1].split("/")[0])
            try:
                with socket.create_connection(("127.0.0.1",port),timeout=.1):
                    return self.brain.copy()
            except OSError:
                return {}

