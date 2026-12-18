"""Local offline STT fallback: whisper.cpp small.en (q5_1, 190 MB).

Why not brain parakeet: bundled brain Python is 3.11, brain local-stt
gates on 3.12/3.13, model 670 MB. whisper.cpp binary+model download
once on first use (hash-checked) to ~/.freefall/stt, then offline.
Primary voice path is Call Muse over the relay; this is fallback.
"""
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

def transcribe(pcm, rate=RATE, prompt="Open YouTube. Search Google. Open settings. Yes. No. Stop."):
    """PCM s16 mono -> text. Raises RuntimeError if not ready/failed."""
    d = stt_dir()
    if not status()["ready"]:
        raise RuntimeError("local speech model not downloaded yet")
    # Quiet mics: normalize gain before whisper.
    import struct as _st
    vals=_st.unpack("<%dh"%(len(pcm)//2),pcm[:len(pcm)//2*2])
    peak=max((abs(v) for v in vals),default=0)
    if 0<peak<12000:
        gain=min(6.0,12000/peak)
        pcm=_st.pack("<%dh"%len(vals),*[max(-32767,min(32767,int(v*gain))) for v in vals])
    wav = d / f"utt-{os.getpid()}-{threading.get_ident()}.wav"
    wav.write_bytes(wav_bytes(pcm, rate))
    try:
        t0 = time.time()
        r = subprocess.run([str(d / "whisper-cli.exe"), "-m", str(d / MODEL["name"]),
                            "-f", str(wav), "-l", "en", "-nt", "-np",
                            "-t", str(min(6, os.cpu_count() or 4)),
                            "--prompt", prompt],
                           capture_output=True, text=True, timeout=120,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0:
            raise RuntimeError("whisper-cli failed: " + (r.stderr or "")[-300:])
        return " ".join(r.stdout.split()), round((time.time() - t0) * 1000)
    finally:
        wav.unlink(missing_ok=True)

class Vad:
    """Energy VAD: feed 20ms s16 frames, get utterances (bytes) out.
    Adaptive noise floor, 700ms end silence, 300ms min speech, 30s cap."""
    def __init__(self, rate=RATE):
        self.rate, self.floor, self.buf, self.speech, self.silence = rate, 300.0, bytearray(), 0, 0
        self.level = 0
    def feed(self, frame):
        n = len(frame) // 2
        if not n: return None
        vals = struct.unpack("<%dh" % n, frame[:n * 2])
        rms = (sum(v * v for v in vals) / n) ** 0.5
        self.level = min(100, int(rms / 60))
        speaking = rms > max(170.0, self.floor * 2.2)
        if not speaking and not self.speech:
            self.floor = self.floor * 0.95 + rms * 0.05
        if speaking:
            self.speech += n; self.silence = 0; self.buf += frame
        elif self.speech:
            self.silence += n; self.buf += frame
            if self.silence > self.rate * 0.7:
                return self._flush()
        if self.speech > self.rate * 30:
            return self._flush()
        return None
    def _flush(self):
        utt, speech = bytes(self.buf), self.speech
        self.buf, self.speech, self.silence = bytearray(), 0, 0
        return utt if speech > self.rate * 0.3 else None
    @property
    def in_speech(self):
        return self.speech > 0
    def current(self):
        return bytes(self.buf)
