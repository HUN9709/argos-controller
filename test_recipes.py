import unittest

import recipes as api


class RecipeTests(unittest.TestCase):
    def setUp(self):
        self.account = dict(id="p", name="local", provider="kiwoom", market="US",
                            binding="a", available=True, reason="unavailable")
        self.theme = dict(id="t@1", symbols=["US:A","US:B","KR:005930"])
        self.fixed = dict(action="test", revision=0, request_id="a"*16)
        self.spec = dict(self.fixed, name="연구 1", theme_id="t@1", market="US", interval=5, policy_id="rule",
                         overrides={"US:A":dict(interval=1, policy_id="rule")})
        self.v = lambda *args: None
        self.r = api.make_recipe([], [self.theme], self.spec, self.v)
        self.body = dict(self.fixed, recipe_id=self.r["id"], account_id="p", symbols=["US:B"],
                         capital=100, cost_bps=5)

    def test_fixed_version_and_fork(self):
        r2 = api.make_recipe([self.r], [self.theme], dict(self.spec, base_id=self.r["id"]), self.v)
        self.assertEqual(self.r["symbols"], ["US:A","US:B"])
        self.assertEqual(r2["id"], self.r["id"][:-1]+"2")
        self.assertFalse(self.r["latest"])
        with self.assertRaises(ValueError):
            api.make_recipe([self.r,r2],[self.theme],dict(self.spec,base_id=self.r["id"]),self.v)

    def test_reject_override_and_policy_injection(self):
        for bad in (dict(interval=True),dict(overrides={"US:X":{}}),dict(api_key="x"),
                    dict(overrides={"US:B":dict(self.spec, interval=1)}),dict(name="12345678")):
            with self.assertRaises(ValueError):
                api.make_recipe([], [self.theme], dict(self.spec,**bad), self.v)

    def test_subset_is_explicit_and_budget_bounded(self):
        for bad in (dict(symbols=[]),dict(symbols=["US:A"]*2),dict(symbols=["KR:005930"]),
                    dict(cost_bps=True),dict(capital=-8),dict(mode="live")):
            with self.assertRaises(ValueError):
                api.start(self.r,self.account,dict(self.body,**bad),"now")

    def test_account_mismatch_pauses_and_forbids_rebinding(self):
        row = api.start(self.r,self.account,self.body,"now")
        self.assertEqual(list(api.running([row])), ["US:B"])
        swapped = dict(self.account,binding="b")
        self.assertTrue(api.pause_invalid([row],[swapped]))
        self.assertEqual(api.running([row]), {})
        with self.assertRaises(ValueError):
            api.lifecycle(row,"resume",swapped)
        api.lifecycle(row,"resume",self.account)
        api.lifecycle(row,"archive",self.account)
        self.assertEqual(api.running([row]), {})
        with self.assertRaises(ValueError):
            api.select([row],row["id"])
