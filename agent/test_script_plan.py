import unittest
import drive_local as d

PLEDGE = (
    "India is my country. All Indians are my brothers and sisters. "
    "I love my country and I am proud of its rich and varied heritage."
)

class PlanTests(unittest.TestCase):
    def kinds(self, text):
        steps = d.script_plan(text)
        self.assertIsNotNone(steps, text)
        return [s[0] for s in steps]

    def test_open_and_type_pledge(self):
        kinds = self.kinds("Open Notepad and type: " + PLEDGE)
        self.assertEqual(kinds, ["open_name", "type"])

    def test_and_inside_pledge_does_not_split(self):
        parts = d.clauses("Open Notepad and type: " + PLEDGE)
        self.assertEqual(len(parts), 2)

    def test_youtube_multistep(self):
        kinds = self.kinds(
            "Open YouTube, search PewDiePie latest video, click the first result, and start the video")
        self.assertIn("search", kinds)
        self.assertIn("click_first", kinds)

    def test_calculator(self):
        kinds = self.kinds("Open Calculator, type 347 times 28, press Equals")
        self.assertEqual(kinds[:3], ["open_name", "type", "keys"])

    def test_mute(self):
        self.assertEqual(self.kinds("mute the microphone"), ["stop"])

    def test_downloads(self):
        self.assertEqual(self.kinds("go to Downloads"), ["open_path"])

    def test_blank_line_chain(self):
        kinds = self.kinds(
            "Open Notepad and type: hello then a blank line then type: Nimbus")
        self.assertEqual(kinds, ["open_name", "type", "keys", "type"])

    def test_unknown_goes_none(self):
        self.assertIsNone(d.script_plan("refactor the entire kernel tomorrow"))

    def test_open_notepad_reuses_one_window(self):
        wins = {"notepad": 0}
        launches = []

        def fake_find(name):
            key = (name or "").casefold()
            return 1 if key.startswith("notepad") and wins["notepad"] else 0

        def fake_resolve(name, hooks):
            launches.append(name)
            if (name or "").casefold().startswith("notepad"):
                wins["notepad"] = 1
            return "C:\\Windows\\System32\\notepad.exe"

        old_find, old_resolve = d.find_window, d.resolve_open
        d.find_window = fake_find
        d.resolve_open = fake_resolve
        try:
            r = {"id": "t", "cancel": False, "step": ""}
            hooks = {
                "open_target": lambda p: None,
                "resolve": lambda n: None,
                "site_url": lambda n: "",
                "point_cursor": lambda *a: None,
                "send_unicode": lambda t: None,
                "finish_now": lambda run, step: run.update(step=step),
                "stop_all": lambda: None,
            }
            for _ in range(5):
                steps = d.script_plan("Open Notepad and type: hello")
                d.run_script(r, steps, hooks)
            self.assertEqual(len(launches), 1)
            self.assertEqual(r.get("step"), "Typed")
        finally:
            d.find_window = old_find
            d.resolve_open = old_resolve

if __name__ == "__main__":
    unittest.main()
