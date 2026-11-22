import hashlib
import unittest

from replay_recorded import FIXTURE, replay


class RecordedReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = replay()

    def test_fixture_is_unmodified(self):
        self.assertEqual(self.report["fixture_sha256"], hashlib.sha256(FIXTURE.read_bytes()).hexdigest())

    def test_historical_cycle_is_not_forced_to_trade(self):
        cycles = self.report["historical_cycles"]
        self.assertEqual(len(cycles), 19)
        self.assertTrue(all(c["aapl"]["side"] == "HOLD" for c in cycles))
        self.assertTrue(all(not c["captured_orders"] for c in cycles))
        self.assertTrue(all(not c["runtime"]["quiet"] for c in cycles))
        self.assertTrue(any("turnover/volume" in c["aapl"]["reason"] for c in cycles))

    def test_historical_option_timestamps_and_spreads_are_not_rewritten(self):
        quotes = self.report["recorded_option_quotes"]
        self.assertEqual(len(quotes), 5)
        self.assertTrue(all(q["age_seconds"] > 120 for q in quotes))
        self.assertTrue(all(not q["liquidity_pass"] for q in quotes))

    def test_full_synthetic_lifecycle_has_protection_and_ratchets(self):
        phases = self.report["synthetic_lifecycle"]["phases"]
        protected = next(e for e in phases[0]["result"]["events"] if e["action"] == "FIRST_FILL_PROTECTED")
        self.assertEqual(protected["fill_price"], 1.53)
        self.assertEqual(protected["take_profit_order_id"], "replay-2")
        self.assertAlmostEqual(protected["fill_half_spread"], 0.02)
        stops = [next(e["stop"] for e in p["result"]["events"] if e["action"] == "MANAGED") for p in phases[1:3]]
        self.assertAlmostEqual(stops[0], 1.53)
        self.assertAlmostEqual(stops[1], 1.7595)
        final = phases[-1]["result"]["events"]
        cancel = next(i for i, e in enumerate(final) if e["action"] == "CANCEL_CONFIRMED")
        sell = next(i for i, e in enumerate(final) if e["action"] == "ORDER")
        self.assertLess(cancel, sell)
        self.assertEqual(self.report["synthetic_lifecycle"]["final_positions"], [])

    def test_captured_requests_cannot_reach_another_account(self):
        captures = self.report["synthetic_lifecycle"]["captured_requests"]
        self.assertEqual([c["operation"] for c in captures],
                         ["submit", "submit", "cancel", "submit", "cancel", "submit", "cancel", "submit"])
        from lifecycle import read_tag
        tags = [read_tag(c.get("text")) for c in captures if c["operation"] == "submit"]
        self.assertTrue(all(t and t.get("p") and t.get("s") for t in tags[1:4]))
        self.assertEqual([t["s"] for t in tags[1:4]], [0.9945, 1.53, 1.7595])
        for capture in captures:
            args = capture["mcp_request"]["arguments"]
            self.assertEqual((args["acc_id"], args["market"]), ("5829927", 100))
        self.assertEqual(self.report["broker_mutations_sent"], 0)

    def test_missing_universe_never_becomes_quiet(self):
        for cycle in self.report["historical_cycles"]:
            self.assertTrue(any(e["action"] == "ERROR" for e in cycle["runtime"]["events"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
