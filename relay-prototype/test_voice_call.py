"""Fake-audio tests: VAD, utterance queue, console transcribe fallback."""
import base64, math, struct, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stt_local
from live_local import Live
import muse_console

def tone(secs, amp=8000):
    return b"".join(struct.pack("<h", int(amp * math.sin(2 * math.pi * 200 * i / 16000)))
                    for i in range(int(secs * 16000)))

def silence(secs):
    return b"\x00\x00" * int(secs * 16000)

# VAD segments speech, ignores silence
vad = stt_local.Vad()
out = None
for i in range(0, len(silence(1)), 640): out = vad.feed(silence(1)[i:i+640]) or out
assert out is None and vad.level == 0
audio = tone(1.5) + silence(1)
for i in range(0, len(audio), 640):
    out = vad.feed(audio[i:i+640]) or out
assert out and len(out) > 16000, "utterance not segmented"
print("vad ok", len(out))

# Call mode: utterance -> outbox wav; reply -> muse event
live = Live(".")
live.mode = "call"
live._utterance(tone(1))
item = live.voice_next()
assert item["type"] == "voice_utterance" and item["duration_ms"] == 1000
assert base64.b64decode(item["audio_b64"])[:4] == b"RIFF"
assert live.call_state == "thinking"
live.voice_reply("Opening YouTube")
assert ["muse", "Opening YouTube"] in list(live.events)
print("call queue ok")

# Console: saves wav, honest no-STT transcript
ev = muse_console.transcribe_voice(item)
assert ev["wav"].endswith(".wav") and os.path.exists(ev["wav"])
assert ev["transcript"] is None or isinstance(ev["transcript"], str)
print("console transcribe:", ev["transcript"], ev.get("stt"))
print("VOICE CALL TESTS OK")
