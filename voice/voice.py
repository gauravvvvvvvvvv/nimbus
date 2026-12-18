"""Freefall Windows voice layer prototype (stdlib only).

Mirrors the brain's voice contract without capturing audio or calling
providers: push-to-talk state machine, shortcut parsing, energy
endpointing, transcript-to-task handoff, TTS queue with interrupt,
STT spec validation against brain specs, and disclosure text.

Brain references (upstream): audio/stt.py specs, audio/vad.py endpoint
rules, audio/local_speech.py model catalog, live/ backends, protocol
channels audio_in/voice_out (PCM16 24 kHz mono).
"""
from __future__ import annotations

import array
import math
import re
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional

# ---------------------------------------------------------------- states

class State(Enum):
    IDLE = "idle"
    LISTENING = "listening"        # shortcut held, mic open
    TRANSCRIBING = "transcribing"  # released, waiting for final transcript
    THINKING = "thinking"          # task handed off, planner working
    SPEAKING = "speaking"          # TTS / live voice playing
    PAUSED = "paused"              # live stop-word pause, or user pause
    ERROR = "error"

# Allowed transitions. ERROR is reachable from anywhere; IDLE from anywhere
# (stop/Esc). SPEAKING -> LISTENING is barge-in via shortcut press.
TRANSITIONS: dict[State, set[State]] = {
    State.IDLE: {State.LISTENING, State.SPEAKING, State.ERROR},
    State.LISTENING: {State.TRANSCRIBING, State.IDLE, State.PAUSED, State.ERROR},
    State.TRANSCRIBING: {State.THINKING, State.IDLE, State.ERROR},
    State.THINKING: {State.SPEAKING, State.IDLE, State.LISTENING, State.PAUSED, State.ERROR},
    State.SPEAKING: {State.IDLE, State.LISTENING, State.PAUSED, State.ERROR},
    State.PAUSED: {State.IDLE, State.LISTENING, State.ERROR},
    State.ERROR: {State.IDLE, State.LISTENING},
}

class InvalidTransition(RuntimeError):
    pass

# ---------------------------------------------------------------- shortcut

_MODIFIERS = {"ctrl", "control", "alt", "shift", "win", "windows", "meta", "super"}
_MOD_CANON = {"control": "ctrl", "windows": "win", "meta": "win", "super": "win"}
_KEYS = {"space", "esc", "escape", "enter", "tab"} | {f"f{i}" for i in range(1, 13)}

@dataclass(frozen=True)
class Shortcut:
    modifiers: frozenset
    key: str

    def __str__(self) -> str:
        order = ["ctrl", "alt", "shift", "win"]
        parts = [m.capitalize() for m in order if m in self.modifiers]
        return "+".join(parts + [self.key.capitalize()])

def parse_shortcut(text: str) -> Shortcut:
    """'ctrl+shift+space' -> Shortcut. A talk shortcut needs a modifier,
    so plain typing can never open the mic."""
    parts = [p.strip().lower() for p in re.split(r"[+\- ]+", text.strip()) if p.strip()]
    if not parts:
        raise ValueError("empty shortcut")
    *mods, key = parts
    canon = set()
    for m in mods:
        if m not in _MODIFIERS:
            raise ValueError(f"unknown modifier {m!r}")
        canon.add(_MOD_CANON.get(m, m))
    if key in _MODIFIERS:
        raise ValueError("shortcut needs a non-modifier key")
    if key == "escape":
        key = "esc"
    if key not in _KEYS and not (len(key) == 1 and key.isalnum()):
        raise ValueError(f"unsupported key {key!r}")
    if not canon:
        raise ValueError("talk shortcut needs a modifier (e.g. ctrl+space)")
    if key == "esc":
        raise ValueError("esc is reserved for stop")
    return Shortcut(frozenset(canon), key)

def default_shortcut(multiple_layouts: bool = False) -> Shortcut:
    # Mac parity: Ctrl+Space, Ctrl+Shift+Space when layout switching uses it.
    return parse_shortcut("ctrl+shift+space" if multiple_layouts else "ctrl+space")

# ---------------------------------------------------------------- STT specs

LOCAL_MODELS = {  # spec: approx download bytes, from brain local_speech.py
    "parakeet:v3": 670_000_000,
    "canary:180m-flash": 582_000_000,
    "whisper:small": 250_000_000,
    "whisper:turbo": 1_086_000_000,
}
HOSTED_VENDORS = {"openai": "OpenAI", "groq": "Groq", "gemini": "Gemini",
                  "deepseek": "DeepSeek"}
KEYLESS_VENDORS = {"openai-compatible", "whisper-local"}

@dataclass(frozen=True)
class SttChoice:
    spec: str
    vendor: str
    model: str
    local: bool          # audio never leaves the machine
    needs_key: bool
    company: Optional[str]  # named in disclosure when hosted

def parse_stt_spec(spec: str) -> SttChoice:
    spec = (spec or "").strip()
    if spec in ("", "off"):
        return SttChoice("off", "off", "", True, False, None)
    if spec in LOCAL_MODELS:
        vendor, model = spec.split(":", 1)
        return SttChoice(spec, vendor, model, True, False, None)
    vendor, _, model = spec.partition(":")
    if vendor == "whisper-local":
        return SttChoice(spec, vendor, model or "whisper-1", True, False, None)
    if vendor in KEYLESS_VENDORS:
        if not model:
            raise ValueError(f"{vendor} needs a model, e.g. {vendor}:whisper-1")
        # Self-hosted may be remote; disclosure must name the base URL host.
        return SttChoice(spec, vendor, model, False, False, "your server")
    if vendor in HOSTED_VENDORS:
        if not model:
            raise ValueError(f"{vendor} needs a model, e.g. {vendor}:<model>")
        return SttChoice(spec, vendor, model, False, True, HOSTED_VENDORS[vendor])
    if vendor == "fake":
        return SttChoice(spec, vendor, model, True, False, None)
    raise ValueError(f"unknown STT spec {spec!r}")

def disclosure(stt: SttChoice, *, speak_replies: bool = False,
               tts_company: Optional[str] = None,
               live_provider: Optional[str] = None) -> str:
    """Plain text shown before first voice use and on every change."""
    if stt.vendor == "off":
        lines = ["Push to talk is off. No audio is captured."]
    elif stt.local and stt.spec in LOCAL_MODELS:
        lines = [f"Your voice is transcribed on this computer by {stt.spec}. "
                 "Audio does not leave the machine."]
    elif stt.vendor == "whisper-local":
        lines = ["Your voice goes to a Whisper server on this computer "
                 "(loopback only). Audio does not leave the machine."]
    else:
        lines = [f"While you hold the talk shortcut, your voice is sent to "
                 f"{stt.company} ({stt.spec}) for transcription."]
    if speak_replies:
        lines.append(f"Replies are spoken by {tts_company}." if tts_company
                     else "Replies are spoken on this computer, no network.")
    if live_provider:
        lines.append(f"Live is on: microphone and screen stream to "
                     f"{live_provider} until you turn Live off.")
    return " ".join(lines)

# ---------------------------------------------------------------- endpointing

def rms_dbfs(pcm: bytes) -> float:
    s = array.array("h")
    s.frombytes(pcm[: len(pcm) // 2 * 2])
    if not s:
        return -120.0
    acc = sum(x * x for x in s) / len(s)
    return -120.0 if acc <= 0 else 20 * math.log10(math.sqrt(acc) / 32768.0)

@dataclass
class Endpointer:
    """Energy gate mirroring brain vad.py defaults, for Live/partials and
    for rejecting empty push-to-talk clips. Push-to-talk endpoint is the
    key release; this decides whether anything was actually said."""
    rate: int = 24000
    margin_db: float = 12.0
    min_db: float = -45.0
    start_ms: int = 90
    hangover_ms: int = 500
    max_utterance_s: float = 20.0
    noise_db: float = -60.0
    _voiced_ms: float = 0.0
    _silent_ms: float = 0.0
    _total_ms: float = 0.0
    active: bool = False
    ended: bool = False

    def feed(self, pcm: bytes) -> Optional[str]:
        """Returns 'start', 'end', or None."""
        if not pcm or self.ended:
            return None
        ms = (len(pcm) // 2) / self.rate * 1000.0
        self._total_ms += ms
        db = rms_dbfs(pcm)
        voiced = db > max(self.min_db, self.noise_db + self.margin_db)
        if not voiced and not self.active:
            self.noise_db = 0.95 * self.noise_db + 0.05 * db
        if self._total_ms >= self.max_utterance_s * 1000:
            self.ended = True
            return "end" if self.active else None
        if not self.active:
            self._voiced_ms = self._voiced_ms + ms if voiced else 0.0
            if self._voiced_ms >= self.start_ms:
                self.active = True
                self._silent_ms = 0.0
                return "start"
            return None
        if voiced:
            self._silent_ms = 0.0
        else:
            self._silent_ms += ms
            if self._silent_ms >= self.hangover_ms:
                self.ended = True
                return "end"
        return None

    @property
    def heard_speech(self) -> bool:
        return self.active or self._voiced_ms >= self.start_ms

# ---------------------------------------------------------------- transcript

_NOISE_TAG = re.compile(r"\[(?:noise|silence|music|inaudible|blank_audio)[^\]]*\]", re.I)
STOP_WORDS = {"stop", "stop it", "cancel", "never mind", "nevermind"}

def clean_transcript(text: str) -> str:
    return re.sub(r"\s+", " ", _NOISE_TAG.sub(" ", text or "")).strip()

def is_stop_word(text: str) -> bool:
    return clean_transcript(text).lower().strip(".! ") in STOP_WORDS

@dataclass(frozen=True)
class TaskRequest:
    text: str
    spoken: bool = True   # protocol input.text.append spoken flag
    language: str = ""

# ---------------------------------------------------------------- TTS queue

def sentence_chunks(text: str, max_len: int = 240) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    out: list[str] = []
    for p in parts:
        while len(p) > max_len:
            cut = p.rfind(" ", 0, max_len) or max_len
            out.append(p[:cut].strip())
            p = p[cut:].strip()
        if p:
            out.append(p)
    return out

@dataclass
class TtsQueue:
    """Sentence queue with hard interrupt. `speak` is the engine callback
    (SAPI/WinRT/provider in the shell); it returns when the chunk ends or
    is interrupted. Prototype drives it synchronously via pump()."""
    speak: Callable[[str], None]
    stop_engine: Callable[[], None] = lambda: None
    _q: deque = field(default_factory=deque)
    speaking: bool = False
    interrupted: int = 0

    def enqueue(self, text: str) -> int:
        chunks = sentence_chunks(text)
        self._q.extend(chunks)
        return len(chunks)

    def pump(self) -> int:
        """Speak queued chunks until empty or interrupted. Returns count."""
        n = 0
        self.speaking = True
        try:
            while self._q:
                self.speak(self._q.popleft())
                n += 1
        finally:
            self.speaking = False
        return n

    def interrupt(self) -> int:
        """Stop now and drop everything queued. Returns dropped count."""
        dropped = len(self._q)
        self._q.clear()
        self.interrupted += 1
        self.stop_engine()
        return dropped

    def __len__(self) -> int:
        return len(self._q)

# ---------------------------------------------------------------- controller

@dataclass
class VoiceController:
    """Push-to-talk + spoken replies + Live UI state, shell-side.

    on_task(TaskRequest) hands the final transcript to the session.
    on_stop() is Esc/stop-word. tts is optional (spoken replies off).
    """
    stt: SttChoice
    shortcut: Shortcut = field(default_factory=lambda: default_shortcut())
    on_task: Callable[[TaskRequest], None] = lambda t: None
    on_stop: Callable[[], None] = lambda: None
    tts: Optional[TtsQueue] = None
    language: str = ""
    live: bool = False
    state: State = State.IDLE
    history: list[State] = field(default_factory=lambda: [State.IDLE])
    last_error: str = ""
    _ep: Optional[Endpointer] = None

    def _go(self, to: State) -> None:
        if to is self.state:
            return
        if to is not State.IDLE and to not in TRANSITIONS[self.state]:
            raise InvalidTransition(f"{self.state.value} -> {to.value}")
        self.state = to
        self.history.append(to)

    # push-to-talk -----------------------------------------------------
    def shortcut_down(self) -> bool:
        """Mic opens only here (or Live on). Pressing while speaking
        interrupts speech first (Mac parity). Returns mic-open."""
        if self.stt.vendor == "off" and not self.live:
            self.last_error = "push to talk is off: pick a speech model or set stt"
            self._go(State.ERROR)
            return False
        if self.state is State.SPEAKING and self.tts:
            self.tts.interrupt()
        if self.state in (State.LISTENING, State.TRANSCRIBING):
            return self.state is State.LISTENING
        self._ep = Endpointer()
        self._go(State.LISTENING)
        return True

    def feed_audio(self, pcm: bytes) -> Optional[str]:
        if self.state is not State.LISTENING or self._ep is None:
            return None
        return self._ep.feed(pcm)

    def shortcut_up(self) -> bool:
        """Release ends the utterance. Empty clip cancels, no task."""
        if self.state is not State.LISTENING:
            return False
        if self._ep is not None and not self._ep.heard_speech:
            self._go(State.IDLE)
            return False
        self._go(State.TRANSCRIBING)
        return True

    def transcript_final(self, text: str) -> Optional[TaskRequest]:
        if self.state is not State.TRANSCRIBING:
            raise InvalidTransition(f"transcript in {self.state.value}")
        cleaned = clean_transcript(text)
        if not cleaned:
            self._go(State.IDLE)
            return None
        if is_stop_word(cleaned):
            self.stop()
            return None
        task = TaskRequest(cleaned, spoken=True, language=self.language)
        self._go(State.THINKING)
        self.on_task(task)
        return task

    def transcript_error(self, reason: str) -> None:
        self.last_error = reason
        self._go(State.ERROR)

    # spoken replies ---------------------------------------------------
    def reply(self, text: str) -> bool:
        """Speak a say/done reply if TTS is on; else just finish."""
        if self.tts is None or not clean_transcript(text):
            if self.state is State.THINKING:
                self._go(State.IDLE)
            return False
        self.tts.enqueue(text)
        self._go(State.SPEAKING)
        self.tts.pump()
        if self.state is State.SPEAKING:
            self._go(State.IDLE)
        return True

    # live / pause / stop ----------------------------------------------
    def set_live(self, on: bool) -> None:
        """Live is explicit, never resumes itself, indicator while on."""
        self.live = on
        if not on and self.state in (State.LISTENING, State.PAUSED):
            self._go(State.IDLE)

    def pause(self) -> None:
        if self.tts:
            self.tts.interrupt()
        self._go(State.PAUSED)

    def stop(self) -> None:
        """Esc / stop word: silence speech, drop utterance, go idle."""
        if self.tts:
            self.tts.interrupt()
        self._ep = None
        self._go(State.IDLE)
        self.on_stop()

    @property
    def mic_open(self) -> bool:
        return self.live or self.state is State.LISTENING
