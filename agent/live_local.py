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

def audio_inputs():
    """Enumerate WinMM inputs without opening a recording stream."""
    import ctypes as ct
    winmm = ct.WinDLL("winmm")
    class Caps(ct.Structure):
        _fields_ = [("mid",ct.c_ushort),("pid",ct.c_ushort),("version",ct.c_uint),
                    ("name",ct.c_wchar*32),("formats",ct.c_uint),
                    ("channels",ct.c_ushort),("reserved",ct.c_ushort)]
    result = []
    for index in range(winmm.waveInGetNumDevs()):
        caps = Caps()
        if winmm.waveInGetDevCapsW(ct.c_size_t(index),ct.byref(caps),ct.sizeof(caps)) == 0:
            result.append({"id":index,"name":caps.name})
    return result

def mic_env(device):
    env=os.environ.copy()
    if device and not str(device).isdigit() and not re.fullmatch(r"[a-f0-9]{64}",str(device)):
        choices=[str(d["id"]) for d in audio_inputs() if d["name"]==device]
        if len(choices)!=1:raise ValueError("Input unavailable. Choose a connected microphone in Voice.")
        device=choices[0]
    if re.fullmatch(r"[0-9]{1,4}",str(device)):
        env["NIMBUS_MIC_DEVICE"]=str(device)
    elif device is not None:
        env.pop("NIMBUS_MIC_DEVICE",None)
    return env

def edit_draft(current,spoken):
    """Only edit text dictated since the most recent start command."""
    words=" ".join(spoken.split())
    command=words.rstrip(".!?")
    match=re.fullmatch(r"(?:remove|delete|erase)(?: the)? last(?: (\d+|one|two|three|four|five|six|seven|eight|nine|ten))? words?",command,re.I)
    if match:
        amount=(match[1] or "1").lower()
        n=int(amount) if amount.isdigit() else "zero one two three four five six seven eight nine ten".split().index(amount)
        spans=list(re.finditer(r"\S+",current))
        if not 0<n<=len(spans): return None
        return current[:spans[-n].start()].rstrip()
    match=re.fullmatch(r"(?:replace|change) (.+?) (?:with|to) (.+)",command,re.I)
    remove=re.fullmatch(r"(?:remove|delete|erase) (?:the words? )?(.+)",command,re.I)
    if match or remove:
        old=(match or remove)[1].strip('"“”')
        hits=list(re.finditer(r"(?<!\w)"+re.escape(old)+r"(?!\w)",current,re.I))
        if not hits:return None
        hit=hits[-1]
        return re.sub(r" +([,.!?])",r"\1",re.sub(" +"," ",current[:hit.start()]+(match[2] if match else "")+current[hit.end():]).strip(" "))
    if re.fullmatch(r"(?:send|submit)(?: it| the email| this)?",command,re.I):return None
    if re.fullmatch(r"(?:new|next) (?:line|paragraph)",command,re.I):
        return current.rstrip()+("\n\n" if "paragraph" in command.lower() else "\n")
    bullet=re.fullmatch(r"(?:new )?bullet(?: point)?[, :] *(.*)",words,re.I)
    if bullet:
        return (current.rstrip()+"\n" if current else "")+"• "+bullet[1].strip()
    punctuation={"comma":",","period":".","full stop":".","question mark":"?","exclamation mark":"!","colon":":"}
    if command.lower() in punctuation:
        return current.rstrip(".,!?: ")+punctuation[command.lower()]
    words=re.sub(r"\s*\b(new paragraph|new line)\b[,.:]?\s*",lambda m:"\n\n" if "paragraph" in m[1].lower() else "\n",words,flags=re.I)
    sep="" if not current or current.endswith(("\n"," ")) or words.startswith("\n") else " "
    return current+sep+words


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
        self.mode="local" 
        self.call_state="idle"  # listening|thinking|speaking
        self.speech=False
        self.peak=0
        self.input_device=""
        self.on_stop=None
        self.turn=0
        self.speech_key=("", "")
        self.speech_prompt=""

    def spawn(self,name,args,env=None):
        proc=subprocess.Popen(args,stdout=subprocess.PIPE if name!="brain" else subprocess.DEVNULL,
            stderr=subprocess.PIPE if name=="mic" else subprocess.DEVNULL,
            stdin=subprocess.PIPE,env=env,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        self.children[name]=proc
        return proc

    def stop(self,error=""):
        with self.guard:
            self.turn+=1
            self.token=""
            self.error=error
            self.ready=False
            self.speech=False
            self.frame=None
            self.frames=0
            self.events.clear()
            self.call_state="idle"
            self.level=0
            self.partial=""
            self.brain={}
            for proc in self.children.values():
                if proc.poll() is None:
                    proc.terminate()
            self.children.clear()

    def start(self,profile,target,env,mode=None,device=None,voice=None):
        with self.guard:
            self.stop()
            self.provider=profile.copy()
            self.mode="local"
            self.call_state="listening"
            if stt_local: stt_local.ensure_async(self._voice_log)
            self.target=target or ""
            self.token=secrets.token_hex(24)
            self.expires=time.monotonic()+1800
            self.last=time.monotonic()
            try:
                self.input_device=device
                self.microphone()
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
                if time.monotonic()-self.last>120:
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
        peak=self.peak
        self.peak=0
        return {**self.diag,"device_name":self.input_device or "Windows default","peak":peak,
                "helper_path":found or self.diag["helper_path"],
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
        self.peak=0; self.ready=False; self.level=0; self.speech=False
        self.diag.update(helper_path=str(exe),spawn_error="",last_error="",state="spawning")
        env=mic_env(getattr(self,"input_device",None))
        device=env.get("NIMBUS_MIC_DEVICE","")
        if stt_local and stt_local.status()["ready"] and os.environ.get("NIMBUS_STT","whisper")!="system":
            try:
                proc=self.spawn("mic",[str(exe),"--pcm"],env=env)

                self._voice_log(f"spawned pcm {exe} pid={proc.pid} mode={self.mode}")
                threading.Thread(target=self.listen_pcm,args=(proc,),daemon=True).start()
                threading.Thread(target=self._stderr,args=(proc,),daemon=True).start()
                return
            except OSError as e:
                self._voice_log("pcm spawn failed, dictation fallback: "+repr(e))
        try:
            proc=self.spawn("mic",[str(exe)]+([device] if device else []),env=env)
        except OSError as e:
            self.diag.update(state="spawn_failed",spawn_error=repr(e))
            self._voice_log("spawn failed: "+repr(e)); raise
        self._voice_log(f"spawned {exe} pid={proc.pid} device={device or 'default'}")
        threading.Thread(target=self.listen,args=(proc,),daemon=True).start()
        threading.Thread(target=self._stderr,args=(proc,),daemon=True).start()

    def _stderr(self,proc):
        for raw in proc.stderr:
            line=raw.decode("utf8","replace").strip()
            if line and not line.startswith("level "):
                self._voice_log("stderr: "+line)
                with self.guard: self.diag["last_error"]=line

    def listen(self,proc):
        for raw in proc.stdout:
            line=raw.decode("utf8","replace").strip()
            if line and not line.startswith("level "):
                self._voice_log("helper: "+line.split(" ")[0])
            kind,_,value=line.partition(" ")
            if kind=="command" and self._stop_phrase(value,proc): continue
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
                self.peak=max(self.peak,vad.level)
                self.ready=True; self.level=vad.level; self.speech=vad.in_speech
                self.diag["level_at"]=time.time()
                self.diag["recognizer"]="whisper.cpp"
                self.diag["state"]="ready"
            if utt and self.token:
                threading.Thread(target=self._decode,args=(proc,utt),daemon=True).start()
        with self.guard:
            if self.children.get("mic") is proc:
                error=self.diag.get("last_error","")
                self.stop(error if error.startswith("error ") else "Microphone stopped")

    def cancel_task(self):
        with self.guard:
            self.turn+=1

            self.events.clear()
            self.partial=""
            self.call_state="listening"
            self.events.append(["task_cancelled",""])

    def mute_mic(self):
        with self.guard:
            if not self.token:return
            self.turn+=1
            quick=self.children.pop("quick",None)
            if quick and quick.poll() is None:quick.terminate()
            proc=self.children.pop("mic",None)
            if proc and proc.poll() is None:proc.terminate()
            self.ready=False
            self.speech=False
            self.peak=0
            self.level=0
            self.partial=""
            self.events.clear()
            self.call_state="idle"
            self.diag["state"]="muted"

    def _stop_phrase(self,text,proc):
        words=" ".join(re.findall(r"[a-z]+",text.lower()))
        if not re.fullmatch(r"(?:(?:hey|nimbus|please) )*(?:stop(?: listening| now| everything| the task)?|cancel(?: task)?|mute|end session|shut up)(?: please| now| stop)*",words):
            return False
        if self.on_stop:
            self.on_stop(proc, keep_listening=False)
        else:
            self.mute_mic()
        return True

    def _decode(self,proc,pcm):
        with self.guard:
            if self.children.get("mic") is not proc or not self.token:return
            turn=self.turn
        try:
            key, model = getattr(self, "speech_key", ("", ""))
            text,ms=stt_local.transcribe(pcm, prompt=getattr(self, "speech_prompt", ""), key=key, model=model)
            self._voice_log(f"recognition {ms}ms")
            if text:
                self._voice_log("heard: " + text[:160])
            if not text or re.fullmatch(r"(?:\[.*?\]|\(.*?\)|[.?!\s]+)",text):return
            if not re.search(r"[A-Za-z]",text) or "-->" in text or text.strip(" .!").upper()=="EMPTY":return
            noise=re.sub(r"(?i)\([^)]*\)|\[[^\]]*\]"," ",text).strip(" .!")
            if re.fullmatch(r"(?i)(?:applause|laughter|music|cheering|blank audio|inaudible|crunching|splashing|humming|whispering)s?",noise):return
            if len(pcm)<6400:return
            import array
            samples=array.array("h")
            samples.frombytes(pcm[:len(pcm)//2*2])
            if max((abs(v) for v in samples), default=0)<120:return
            if turn!=self.turn or self._stop_phrase(text,proc):return
            with self.guard:
                if self.children.get("mic") is proc and self.turn==turn:
                    self.events.append(["command",text])
        except Exception as exc:
            self._voice_log("Speech failed "+str(exc))
            with self.guard:
                if self.children.get("mic") is proc:self.events.append(["error","Speech unavailable"])

    def note(self,line):
        self._voice_log(line)

    def voice_test(self,device=None):
        """Settings test: spawn ONLY the mic helper (no screen/brain),
        report helper path/state/level/last error. Auto-stops in 15s."""
        with self.guard:
            self._voice_log("voice_test requested")
            if stt_local: stt_local.ensure_async(self._voice_log)
            if self.token:
                return {**self.diagnostics(),"note":"Live already running"}
            proc=self.children.get("mic")
            if not proc or proc.poll() is not None:
                self.input_device=device
                self.microphone()
                threading.Timer(12,self._test_stop,args=(self.children.get("mic"),)).start()
            return self.diagnostics()

    def _test_stop(self,expected=None):
        with self.guard:
            if self.token or (expected is not None and self.children.get("mic") is not expected): return
            proc=self.children.pop("mic",None)
            if proc and proc.poll() is None: proc.terminate()
            self.ready=False; self.level=0; self.diag["state"]="idle"

    def select_input(self,device):
        mic_env(device)
        with self.guard:
            old=self.input_device
            if "mic" not in self.children or not self.token:
                self.input_device=device
                return False
            self.turn+=1
            self.events.clear()
            for name in ("mic","quick"):
                proc=self.children.pop(name,None)
                if proc and proc.poll() is None:proc.terminate()
            self.input_device=device
            try:self.microphone()
            except Exception:
                self.input_device=old
                self.microphone()
                raise
            return True

    def valid(self,m,selected):
        with self.guard:
            return bool(self.token and m.get("session")==self.token and selected==self.provider
                        and (m.get("private") or "")==self.target and time.monotonic()<self.expires)

    def poll(self,m):
        with self.guard:
            if not self.token or m.get("session")!=self.token:
                return {"ended":True,"reason":self.error or "Session ended"}
            self.last=time.monotonic()
            if m.get("action")=="mute" and m.get("muted")!=("mic" not in self.children):
                self.turn+=1
                quick=self.children.pop("quick",None)
                if quick and quick.poll() is None:quick.terminate()
                proc=self.children.pop("mic",None)
                if proc:
                    proc.terminate()
                    self.ready=False;self.speech=False;self.peak=0;self.diag["state"]="muted"
                    self.level=0
                    self.partial=""
                    self.events.clear()
                else: self.microphone()
            preview=base64.b64encode(self.frame).decode() if self.frame and m.get("preview") else ""

            result={"speech":self.speech,"listening":self.ready,"muted":"mic" not in self.children,"level":self.level,
                "frames":self.frames,"preview":preview,"partial":self.partial,"events":list(self.events),
                "mode":self.mode,"call_state":self.call_state}
            self.events.clear()
            return result

