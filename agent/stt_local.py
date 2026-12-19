"""Offline voice recognition with a verified model download."""
import hashlib, io, json, os, struct, subprocess, threading, time, urllib.request, wave, zipfile
from pathlib import Path

RATE = 16000
MODEL = {"name": "ggml-small.en-q5_1.bin", "size": 190098681,
         "sha256": "bfdff4894dcb76bbf647d56263ea2a96645423f1669176f4844a1bf8e478ad30",
         "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small.en-q5_1.bin"}
BINZIP = {"name": "whisper-bin-x64.zip", "size": 3824814,
          "sha256": "b2ef45d9dae84df20437fd75346bd24e2f4ecc49f8292ca2545ab8890d342d89",
          "url": "https://github.com/ggml-org/whisper.cpp/releases/download/v1.8.0/whisper-bin-x64.zip"}
KEEP = {"whisper-cli.exe", "whisper.dll", "ggml.dll", "ggml-base.dll", "ggml-cpu.dll"}
_state = {"status": "unknown", "progress": 0.0, "error": ""}
_lock = threading.Lock()

def stt_dir():
    return Path(os.environ.get("NIMBUS_STT_DIR", Path.home() / ".freefall" / "stt"))

def _ok(p, spec):
    return p.is_file() and p.stat().st_size == spec["size"]

def status():
    d = stt_dir()
    ready = _ok(d / MODEL["name"], MODEL) and (d / "whisper-cli.exe").is_file()
    return {"engine": "whisper.cpp small.en q5_1", "ready": ready,
            "model_mb": round(MODEL["size"] / 1e6), "dir": str(d),
            **({} if ready else _state)}

def _download(spec, dest, progress):
    tmp = dest.with_suffix(dest.suffix + ".part")
    h, got = hashlib.sha256(), 0
    req = urllib.request.Request(spec["url"], headers={"User-Agent": "Nimbus"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        while chunk := r.read(1 << 20):
            got += len(chunk)
            if got > spec["size"]:
                raise RuntimeError("download larger than expected")
            f.write(chunk); h.update(chunk); progress(got / spec["size"])
    if got != spec["size"] or h.hexdigest() != spec["sha256"]:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"hash/size mismatch for {spec['name']}")
    tmp.replace(dest)

def ensure(log=lambda s: None):
    """Download binary+model if missing. Returns True when ready."""
    with _lock:
        if status()["ready"]:
            _state.update(status="ready", progress=1.0, error=""); return True
        d = stt_dir(); d.mkdir(parents=True, exist_ok=True)
        try:
            if not (d / "whisper-cli.exe").is_file():
                _state.update(status="downloading whisper.cpp", progress=0.0)
                z = d / BINZIP["name"]; _download(BINZIP, z, lambda p: None)
                with zipfile.ZipFile(z) as zf:
                    for n in zf.namelist():
                        if Path(n).name in KEEP:
                            (d / Path(n).name).write_bytes(zf.read(n))
                z.unlink(missing_ok=True)
            if not _ok(d / MODEL["name"], MODEL):
                _state.update(status="downloading speech model (190 MB)", progress=0.0)
                _download(MODEL, d / MODEL["name"],
                          lambda p: _state.update(progress=round(p, 3)))
            _state.update(status="ready", progress=1.0, error="")
            log("stt ready: whisper.cpp small.en")
            return True
        except Exception as e:
            _state.update(status="failed", error=str(e))
            log("stt download failed: " + repr(e))
            return False

def ensure_async(log=lambda s: None):
    threading.Thread(target=ensure, args=(log,), daemon=True).start()

def wav_bytes(pcm, rate=RATE):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()

def gemini_transcribe(pcm, rate, key, model):
    """Send one utterance to Gemini and return the spoken words."""
    import base64
    audio = base64.b64encode(wav_bytes(pcm, rate)).decode("ascii")
    body = json.dumps({
        "contents": [{"role": "user", "parts": [
            {"inline_data": {"mime_type": "audio/wav", "data": audio}},
            {"text": "This is a computer voice command. Return only the words that were clearly spoken. If there is no clear speech, or the audio is noise, return EMPTY."},
        ]}],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 256},
    }).encode()
    req = urllib.request.Request(
        "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % model,
        data=body,
        headers={"x-goog-api-key": key, "content-type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    parts = []
    for cand in data.get("candidates", []):
        for part in cand.get("content", {}).get("parts", []):
            if part.get("text") and not part.get("thought"):
                parts.append(part["text"])
    return " ".join("".join(parts).split())


def transcribe(pcm, rate=RATE, prompt="", key="", model=""):
    """PCM s16 mono -> text. Local whisper.cpp; Gemini STT is opt-in only."""
    if key and model and os.environ.get("NIMBUS_STT", "").lower() == "gemini":
        t0 = time.time()
        try:
            text = gemini_transcribe(pcm, rate, key, model)
            if text:
                return text, round((time.time() - t0) * 1000)
        except Exception:
            pass
    return whisper_transcribe(pcm, rate, prompt)


def whisper_transcribe(pcm, rate=RATE, prompt=""):
    """PCM s16 mono -> text. Raises RuntimeError if not ready/failed."""
    d = stt_dir()
    if not status()["ready"]:
        raise RuntimeError("local speech model not downloaded yet")
    # Quiet mics: normalize gain before whisper.
    import struct as _st
    vals=_st.unpack("<%dh"%(len(pcm)//2),pcm[:len(pcm)//2*2])
    peak=max((abs(v) for v in vals),default=0)
    if 0<peak<12000:
        gain=min(16.0,12000/peak)
        pcm=_st.pack("<%dh"%len(vals),*[max(-32767,min(32767,int(v*gain))) for v in vals])
    wav = d / f"utt-{os.getpid()}-{threading.get_ident()}.wav"
    wav.write_bytes(wav_bytes(pcm, rate))
    try:
        t0 = time.time()
        # 50 encoder positions per second plus padding for short commands.
        context = min(1500, max(192, (len(pcm)*25 + rate-1)//rate + 64))
        r = subprocess.run([str(d / "whisper-cli.exe"), "-m", str(d / MODEL["name"]),
                            "-f", str(wav), "-l", "en", "-nt", "-np",
                            "-t", str(min(4, os.cpu_count() or 4)),
                            "-ac", str(context), "-bs", "5", "-bo", "5", "-nf",
                            "--prompt", prompt],
                           capture_output=True, encoding="utf-8", errors="replace", timeout=max(7,len(pcm)/rate),
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0:
            raise RuntimeError("whisper-cli failed: " + (r.stderr or "")[-300:])
        return " ".join(r.stdout.split()), round((time.time() - t0) * 1000)
    finally:
        wav.unlink(missing_ok=True)

class Vad:
    """20 ms PCM frames. Require sustained speech before animating or decoding."""
    def __init__(self, rate=RATE):
        from collections import deque
        try:
            import webrtcvad
            self.detector=webrtcvad.Vad(2)
        except ImportError:
            self.detector=None
        self.rate=rate
        self.floor=24.
        self.level=0
        self.history=deque(maxlen=10)
        self.buf=bytearray()
        self.silence=0

    def feed(self, frame):
        if len(frame)!=self.rate//25: return None
        vals=struct.unpack("<%dh" % (len(frame)//2),frame)
        rms=(sum(x*x for x in vals)/len(vals))**.5
        self.level=min(100,int(rms/6))
        voice=self.detector is None or self.detector.is_speech(frame,self.rate)
        # Reject isolated peaks, even during WebRTC's hangover period.
        peak=max(abs(x) for x in vals)
        voiced=voice and rms>max(38,self.floor*1.75) and peak<7.5*rms
        if not self.buf:
            if not voice or rms<self.floor*1.6:
                self.floor=.96*self.floor+.04*min(700,rms)
            self.history.append((frame,voiced))
            if not voiced or sum(hit for _,hit in self.history)<5: return None
            self.buf.extend(b"".join(f for f,_ in self.history))
            self.history.clear()
        else:
            self.buf.extend(frame)
        self.silence=0 if voiced else self.silence+1
        if self.silence>=30 or len(self.buf)>=self.rate*60:
            clip=bytes(self.buf)
            self.buf.clear()
            self.silence=0
            return clip
        return None

    @property
    def in_speech(self):
        return bool(self.buf) and self.silence<6

    def current(self):
        return bytes(self.buf)
