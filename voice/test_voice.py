import struct
import unittest

from voice import (Endpointer, InvalidTransition, State, TaskRequest,
                   TtsQueue, VoiceController, clean_transcript,
                   default_shortcut, disclosure, is_stop_word,
                   parse_shortcut, parse_stt_spec, sentence_chunks)

def pcm(db_amp: int, ms: int, rate: int = 24000) -> bytes:
    n = rate * ms // 1000
    return struct.pack(f"<{n}h", *([db_amp] * n))

LOUD = pcm(8000, 100)    # about -12 dBFS
QUIET = pcm(10, 100)     # about -70 dBFS

class ShortcutTest(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(str(default_shortcut()), "Ctrl+Space")
        self.assertEqual(str(default_shortcut(True)), "Ctrl+Shift+Space")

    def test_parse_variants(self):
        self.assertEqual(parse_shortcut("Control+Shift+Space"),
                         parse_shortcut("ctrl+shift+space"))
        self.assertEqual(str(parse_shortcut("win+f9")), "Win+F9")

    def test_rejects(self):
        for bad in ("", "space", "ctrl", "ctrl+esc", "hyper+space", "ctrl+banana"):
            with self.assertRaises(ValueError, msg=bad):
                parse_shortcut(bad)

class SttSpecTest(unittest.TestCase):
    def test_local(self):
        c = parse_stt_spec("parakeet:v3")
        self.assertTrue(c.local); self.assertFalse(c.needs_key)
        self.assertTrue(parse_stt_spec("whisper-local").local)

    def test_hosted_and_keyless(self):
        c = parse_stt_spec("openai:gpt-4o-mini-transcribe")
        self.assertFalse(c.local); self.assertTrue(c.needs_key)
        self.assertEqual(c.company, "OpenAI")
        self.assertFalse(parse_stt_spec("openai-compatible:whisper-1").needs_key)

    def test_off_and_bad(self):
        self.assertEqual(parse_stt_spec("off").vendor, "off")
        for bad in ("openai", "nope:model", "openai-compatible"):
            with self.assertRaises(ValueError, msg=bad):
                parse_stt_spec(bad)

    def test_disclosure(self):
        self.assertIn("does not leave", disclosure(parse_stt_spec("parakeet:v3")))
        self.assertIn("sent to OpenAI",
                      disclosure(parse_stt_spec("openai:gpt-4o-mini-transcribe")))
        self.assertIn("Live is on", disclosure(
            parse_stt_spec("off"), live_provider="Gemini Live"))

class EndpointerTest(unittest.TestCase):
    def test_start_and_hangover_end(self):
        ep = Endpointer()
        self.assertEqual(ep.feed(LOUD), "start")
        for _ in range(4):
            self.assertIsNone(ep.feed(QUIET))
        self.assertEqual(ep.feed(QUIET), "end")
        self.assertTrue(ep.heard_speech)

    def test_silence_never_starts(self):
        ep = Endpointer()
        for _ in range(10):
            self.assertIsNone(ep.feed(QUIET))
        self.assertFalse(ep.heard_speech)

class TtsTest(unittest.TestCase):
    def test_chunks_and_pump(self):
        spoken = []
        q = TtsQueue(speak=spoken.append)
        self.assertEqual(q.enqueue("Done. It is saved! Anything else?"), 3)
        self.assertEqual(q.pump(), 3)
        self.assertEqual(spoken[0], "Done.")

    def test_interrupt_drops_queue(self):
        stopped = []
        q = TtsQueue(speak=lambda s: None,
                     stop_engine=lambda: stopped.append(True))
        q.enqueue("One. Two. Three.")
        self.assertEqual(q.interrupt(), 3)
        self.assertEqual(len(q), 0); self.assertTrue(stopped)

    def test_long_sentence_split(self):
        self.assertTrue(all(len(c) <= 240
                            for c in sentence_chunks("word " * 200)))

class ControllerTest(unittest.TestCase):
    def make(self, spec="parakeet:v3", tts=None):
        tasks, stops = [], []
        vc = VoiceController(parse_stt_spec(spec), on_task=tasks.append,
                             on_stop=lambda: stops.append(True), tts=tts)
        return vc, tasks, stops

    def test_happy_path(self):
        vc, tasks, _ = self.make()
        self.assertTrue(vc.shortcut_down()); self.assertTrue(vc.mic_open)
        vc.feed_audio(LOUD)
        self.assertTrue(vc.shortcut_up())
        self.assertFalse(vc.mic_open)
        task = vc.transcript_final("[noise] open notepad")
        self.assertEqual(task, TaskRequest("open notepad", True, ""))
        self.assertEqual(tasks, [task])
        self.assertIs(vc.state, State.THINKING)
        self.assertFalse(vc.reply("Opened."))  # TTS off by default
        self.assertIs(vc.state, State.IDLE)

    def test_empty_clip_cancels(self):
        vc, tasks, _ = self.make()
        vc.shortcut_down(); vc.feed_audio(QUIET)
        self.assertFalse(vc.shortcut_up())
        self.assertIs(vc.state, State.IDLE); self.assertEqual(tasks, [])

    def test_stop_word(self):
        vc, tasks, stops = self.make()
        vc.shortcut_down(); vc.feed_audio(LOUD); vc.shortcut_up()
        self.assertIsNone(vc.transcript_final("Stop."))
        self.assertIs(vc.state, State.IDLE); self.assertTrue(stops)
        self.assertTrue(is_stop_word("never mind"))

    def test_off_refuses_before_recording(self):
        vc, _, _ = self.make("off")
        self.assertFalse(vc.shortcut_down())
        self.assertIs(vc.state, State.ERROR); self.assertFalse(vc.mic_open)

    def test_spoken_reply_and_barge_in(self):
        spoken = []
        q = TtsQueue(speak=spoken.append)
        vc, _, _ = self.make(tts=q)
        vc.shortcut_down(); vc.feed_audio(LOUD); vc.shortcut_up()
        vc.transcript_final("open notepad")
        self.assertTrue(vc.reply("Opened Notepad."))
        self.assertEqual(spoken, ["Opened Notepad."])
        self.assertIs(vc.state, State.IDLE)

    def test_invalid_transcript_state(self):
        vc, _, _ = self.make()
        with self.assertRaises(InvalidTransition):
            vc.transcript_final("hello")

    def test_live_mic_and_pause(self):
        vc, _, _ = self.make()
        vc.set_live(True); self.assertTrue(vc.mic_open)
        vc.shortcut_down(); vc.pause()
        self.assertIs(vc.state, State.PAUSED)
        vc.set_live(False); self.assertIs(vc.state, State.IDLE)
        self.assertFalse(vc.mic_open)

    def test_clean(self):
        self.assertEqual(clean_transcript(" [music]  hi   there "), "hi there")

if __name__ == "__main__":
    unittest.main()
