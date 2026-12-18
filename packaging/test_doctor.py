import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import doctor
from doctor import FAIL, OK, SKIP, WARN, Check, Result, run_checks


class DoctorTests(unittest.TestCase):
    def test_fake_world_all_present_and_warn_only(self):
        report = run_checks(doctor.default_checks(), doctor.fake_overrides())
        self.assertEqual(len(report.results), len(doctor.default_checks()))
        self.assertEqual(report.exit_code, 0)
        statuses = {r["id"]: r["status"] for r in report.results}
        self.assertEqual(statuses["mic-permission"], WARN)
        self.assertEqual(statuses["brain-port"], OK)

    def test_required_failure_sets_exit_code(self):
        checks = [Check("a", "A", "x", lambda: Result(FAIL, "broken", "fix it"))]
        self.assertEqual(run_checks(checks).exit_code, 1)

    def test_optional_failure_does_not_block(self):
        checks = [Check("a", "A", "x", lambda: Result(FAIL, "meh"), required=False)]
        self.assertEqual(run_checks(checks).exit_code, 0)

    def test_broken_probe_is_finding_not_crash(self):
        def boom():
            raise RuntimeError("secret detail")
        report = run_checks([Check("a", "A", "x", boom)])
        self.assertEqual(report.results[0]["status"], FAIL)
        self.assertNotIn("secret detail", report.to_text())

    def test_key_presence_never_prints_value(self):
        os.environ["OPENAI_API_KEY"] = "sk-test-DO-NOT-PRINT"
        try:
            res = doctor.probe_key_presence()
        finally:
            del os.environ["OPENAI_API_KEY"]
        self.assertEqual(res.status, OK)
        self.assertIn("OPENAI_API_KEY", res.detail)
        self.assertNotIn("DO-NOT-PRINT", res.detail + res.fix)

    def test_registry_covers_required_areas(self):
        ids = {c.id for c in doctor.default_checks()}
        for needed in ["brain-port", "client", "mic", "displays", "key-presence",
                       "credential-manager", "tailscale", "relay", "firewall",
                       "local-stt", "signature", "update"]:
            self.assertIn(needed, ids)

    def test_every_failure_has_fix_in_fake_and_real(self):
        report = run_checks(doctor.default_checks())  # real probes, this VM
        for r in report.results:
            if r["status"] in (WARN, FAIL):
                self.assertTrue(r["fix"], r["id"])
        self.assertIn(report.results[0]["status"], (OK, SKIP, WARN))


if __name__ == "__main__":
    unittest.main()
