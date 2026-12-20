"""4.5.4 controller in isolation, using synthetic inputs and a virtual clock."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import sqlite3
import unittest

from research_work import Work, OutOfBudget


POLICY = dict(mode="auto", save=True, handoff=False, daily=100, monthly=150)


class Research(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 18, 1, tzinfo=timezone.utc).timestamp()
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.addCleanup(self.db.close)
        self.work = Work(self.db, lambda:self.now, create=True)

    def begin(self, n=1):
        self.symbols = [str(900001+i) for i in range(n)]
        self.job = self.work.start(3, 1, self.symbols, POLICY)
        return self.work.request(self.job, 1, POLICY, 4)

    def finish(self, req, code="ok", version=1):
        result = {k:req[k] for k in ("dataset", "model", "symbol", "as_of")}
        result.update(evidence="fixture-"+req["symbol"], score=0.5, calibration="raw-direction-5m.v1",
                      horizon=300, analyzed_at=datetime.fromtimestamp(self.now, timezone(timedelta(hours=9))).isoformat())
        return self.work.finish(req, version, result, 2, 100, 20, 10, code=code)

    def test_03_frozen_order_quota_and_explicit_permission_for_remaining_five(self):
        req = self.begin(15)
        fixed = list(self.symbols)
        self.symbols.reverse()
        for i in range(10):
            self.assertEqual(req["symbol"], fixed[i])
            self.assertTrue(self.finish(req))
            self.assertFalse(self.finish(req))
            req = self.work.request(self.job, 1, POLICY, 4)
        self.assertIsNone(req)
        self.assertEqual(self.work.job()["remaining"], fixed[10:])
        self.assertEqual(self.work.job()["status"], "paused")
        allowed = dict(POLICY, handoff=True)
        self.work.resume(2, allowed)
        for i in range(10, 15):
            req = self.work.request(self.job, 2, allowed, 4)
            self.assertEqual((req["model"], req["symbol"]), ("B", fixed[i]))
            self.assertTrue(self.finish(req, version=2))
        self.assertEqual(self.work.job()["status"], "completed")
        self.assertEqual(self.work.cost()["spent"], 30)
        self.assertEqual(len(self.work.pending()), 15)

    def test_14_only_non_order_research_is_allowed(self):
        for purpose in ("capture", "paper", "operations", "comparison", "diagnostic"):
            with self.assertRaises(ValueError):
                self.work.start(1, 1, ["900001"], POLICY, purpose=purpose)
        with self.assertRaises(ValueError):
            self.work.reserve("research", "A", 3, POLICY)

    def test_14_auth_blocks_connection_quota_pauses_transient_retries_once(self):
        for code, reason in (("quota", "한도"), ("transient", "재시도"), ("auth", "인증")):
            req = self.begin()
            self.assertFalse(self.finish(req, code))
            if code == "transient":
                self.assertEqual(self.work.job()["status"], "running")
                req = self.work.request(self.job, 1, POLICY, 4)
                self.assertFalse(self.finish(req, code))
                self.assertEqual(self.work.cost()["retry"], 2)
            self.assertIn(reason, self.work.job()["reason"])
            self.assertIsNone(self.work.request(self.job, 1, POLICY, 4))
            self.work.stop()
        with self.assertRaises(OutOfBudget):
            self.work.reserve("summary", "A", 5, POLICY)

    def test_16_competing_reservations_lost_response_and_budget_rollover(self):
        def compete(kind):
            try:
                return self.work.reserve(kind, "A", 70, POLICY)
            except OutOfBudget:
                return None
        with ThreadPoolExecutor(2) as pool:
            approved = list(filter(None, pool.map(compete, ("summary", "chat"))))
        self.assertEqual(len(approved), 1)
        self.work.settle(approved[0], None, 0, 0, 200, "timeout")
        self.assertEqual(self.work.cost()["reserved"], 70)
        for kind in ("chat", "summary"):
            with self.assertRaises(OutOfBudget):
                self.work.reserve(kind, "B", 31, POLICY)
        self.work.settle(approved[0], 70, 200, 10, 200)
        self.assertEqual(self.work.cost()["reserved"], 0)
        self.now += 86400
        self.assertEqual(self.work.cost()["spent"], 0)
        with self.assertRaises(OutOfBudget):
            self.work.reserve("summary", "A", 81, POLICY)
        self.now += 86400*15
        self.assertEqual(self.work.cost()["month"], 0)

    def test_timeout_late_response_costs_both_attempts_and_adopts_only_the_replacement(self):
        first = self.begin()
        self.assertFalse(self.finish(first, "timeout"))
        self.assertEqual(self.work.cost()["reserved"], 4)
        self.work.resume(1, POLICY)
        second = self.work.request(self.job, 1, POLICY, 4)
        self.assertNotEqual(first["attempt"], second["attempt"])
        self.assertFalse(self.finish(first))
        self.assertTrue(self.finish(second))
        self.assertEqual(self.work.cost()["spent"], 4)
        self.assertEqual(self.work.cost()["reserved"], 0)
        self.assertEqual(len(self.work.pending()), 1)

    def test_policy_change_while_inflight_requires_fresh_activation_and_new_reservation(self):
        prior = self.begin()
        self.assertIsNone(self.work.request(self.job, 1, POLICY, 4))
        self.work.stop(paused=True)
        self.work.resume(2, POLICY)
        current = self.work.request(self.job, 2, POLICY, 4)
        self.assertNotEqual(prior["attempt"], current["attempt"])
        self.assertEqual(self.work.cost()["reserved"], 8)
        self.assertFalse(self.finish(prior, version=2))
        self.assertTrue(self.finish(current, version=2))
        self.assertEqual(self.work.cost()["spent"], 4)

    def test_deadline_stopped_and_recovered_calls_cannot_publish(self):
        req = self.begin()
        self.now += 300
        self.assertFalse(self.finish(req))
        with self.assertRaises(ValueError):
            self.work.resume(1, POLICY)
        self.work.stop()
        req = self.begin()
        self.work.stop()
        self.assertFalse(self.finish(req))
        req = self.begin()
        self.work.recover()
        self.assertEqual(self.work.job()["status"], "paused")
        self.assertFalse(self.finish(req))
        self.assertEqual(self.work.pending(), [])
        self.assertEqual(self.work.cost()["spent"], 6)

    def test_mismatched_policy_or_result_never_publishes(self):
        req = self.begin()
        self.assertFalse(self.finish(req, version=2))
        self.work.stop()
        req = self.begin()
        self.assertFalse(self.work.finish(req, 1, dict(model="B"), 2, 0, 0, 0))
        self.assertEqual(self.work.job()["completed"], 0)
        self.assertEqual(self.work.pending(), [])
