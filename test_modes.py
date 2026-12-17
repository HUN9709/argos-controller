import json
import unittest

if __package__:
    from .modes import ModeController
    from .run import demo
else:
    from modes import ModeController
    from run import demo


class ModeTests(unittest.TestCase):
    def test_initial_and_restart(self):
        c = ModeController()
        self.assertEqual((c.mode, c.generation), ("off", 0))
        self.assertFalse(any(c.can_trade(m) for m in ("off", "paper", "live", None)))
        self.assertFalse(c.snapshot()["live_available"])
        c.set_mode("paper")
        self.assertEqual(ModeController().mode, "off")

    def test_paper_toggle_and_stale_generation(self):
        c = ModeController()
        first = c.set_mode("paper")
        self.assertTrue(c.can_trade("paper"))
        self.assertEqual(c.set_mode("paper"), first)
        self.assertFalse(c.set_mode("off")["paper_enabled"])
        self.assertEqual(c.set_mode("paper")["generation"], first["generation"] + 2)
        self.assertEqual(c.snapshot(), json.loads(json.dumps(c.snapshot())))

    def test_live_denied_even_after_confirmation(self):
        c = ModeController()
        for initial in ("off", "paper"):
            before = c.set_mode(initial)
            for confirmed in (False, True):
                with self.assertRaises(ValueError):
                    c.set_mode("live", confirmed=confirmed)
                self.assertEqual(c.snapshot(), before)
                self.assertFalse(c.can_trade("live"))

    def test_malformed_request_and_snapshot_isolation(self):
        c = ModeController()
        for value in ("LIVE", 1, None, True, [], " paper"):
            with self.assertRaises(ValueError):
                c.set_mode(value)
        with self.assertRaises(ValueError):
            c.set_mode("paper", confirmed="false")
        snapshot = c.snapshot()
        snapshot["mode"] = "live"
        self.assertEqual((c.mode, c.generation), ("off", 0))

    def test_demo_is_repeatable_and_requires_manual_recovery(self):
        first = demo()
        self.assertEqual(first, json.loads(json.dumps(demo())))
        result = first["result"]
        steps = result["steps"]
        self.assertEqual([s["paper_allowed"] for s in steps], [True] + [False] * 6 + [True, False])
        self.assertEqual(len(steps[4]["state"]["locks"]), 3)
        self.assertFalse(result["old_generation_allowed"])
        self.assertEqual(result["final_mode"]["mode"], "off")
