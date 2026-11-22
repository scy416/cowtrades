import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
from risk import RiskError
from spreads import iv_gate, legal, select

TS = "2026-11-20T15:30:00Z"
EXPIRY = "2026-12-04"


def call(strike, delta, bid, ask, oi=2000, code=None, expiry=EXPIRY, kind="CALL", multiplier=100):
    return {"code": code or "US.AAPL%s%s%06d" % (expiry.replace("-", "")[2:], "C" if kind == "CALL" else "P",
                                                  int(strike * 1000)),
            "type": kind, "strike": strike, "expiry": expiry, "bid": bid, "ask": ask, "delta": delta,
            "open_interest": oi, "multiplier": multiplier, "ts": TS}


def chain():
    return [call(98, 0.70, 1.48, 1.50), call(100, 0.52, 0.64, 0.66), call(102, 0.30, 0.30, 0.31),
            call(104, 0.20, 0.19, 0.20)]


def job(**change):
    j = {"ticker": "AAPL", "iv_percentile": 0.82, "net_assets": 100000, "expiry_days": 8,
         "chain": chain(), "expiry": EXPIRY}
    j.update(change)
    return j


class Gate(unittest.TestCase):
    def test_iv_must_be_rich(self):
        self.assertTrue(iv_gate({"iv_percentile": 0.7}))
        self.assertFalse(iv_gate({"iv_percentile": 0.69}))
        with self.assertRaises(RiskError): iv_gate({"iv_percentile": 82})


class Selection(unittest.TestCase):
    def test_long_and_short_legs_from_the_same_expiry(self):
        plan = select(job())
        self.assertEqual(plan["action"], "SPREAD")
        self.assertEqual(plan["long"]["strike"], 100)
        self.assertEqual(plan["short"]["strike"], 102)
        self.assertEqual((plan["long"]["role"], plan["short"]["role"]), ("LONG", "SHORT"))
        self.assertAlmostEqual(plan["debit"], 0.66 - 0.30, places=4)
        self.assertEqual(plan["contracts"], 1)
    def test_insufficient_iv_returns_no_spread(self):
        self.assertEqual(select(job(iv_percentile=0.4))["action"], "NO_SPREAD")
    def test_short_strike_must_be_higher(self):
        rows = chain()
        rows[2]["strike"] = 99
        self.assertEqual(select(job(chain=rows))["action"], "NO_SPREAD")
    def test_short_leg_requires_its_own_delta_band(self):
        rows = chain()
        rows[2]["delta"] = 0.45
        self.assertEqual(select(job(chain=rows))["action"], "NO_SPREAD")
    def test_thin_or_wide_chain_is_not_tradeable(self):
        for field, value in (("open_interest", 10), ("ask", 2.60)):
            rows = chain()
            rows[0][field] = value
            with self.assertRaises(RiskError):
                select(job(chain=rows))
    def test_negative_or_zero_debit_is_refused(self):
        rows = chain()
        rows[2].update(bid=0.80, ask=0.81)
        self.assertEqual(select(job(chain=rows))["action"], "NO_SPREAD")
    def test_premium_cap(self):
        rows = chain()
        self.assertEqual(select(job(chain=rows, net_assets=600))["action"], "NO_SPREAD")
        self.assertEqual(select(job(chain=rows))["action"], "SPREAD")
    def test_qqq_and_puts_are_not_spread_underlyings(self):
        rows = chain()
        rows[0]["code"] = "US.QQQ261204C100000"
        with self.assertRaises(RiskError):
            select(job(chain=rows))
        rows = chain()
        rows[0].update(type="PUT", code="US.AAPL261204P100000")
        with self.assertRaises(RiskError):
            select(job(chain=rows))
    def test_expiry_floor_and_explicit_expiry(self):
        self.assertEqual(select(job(expiry_days=4))["action"], "NO_SPREAD")
        other = copy.deepcopy(chain())
        for row in other:
            row["expiry"] = "2026-12-18"
        self.assertEqual(select(job(chain=other, expiry=EXPIRY))["action"], "NO_SPREAD")


class LegOrder(unittest.TestCase):
    def test_open_buys_the_long_leg_first(self):
        open_legs = select(job())["legs"]["open"]
        self.assertEqual([s["action"] for s in open_legs], ["BUY", "SELL"])
        self.assertEqual(open_legs[0]["code"], "US.AAPL261204C100000")
    def test_close_covers_the_short_leg_first(self):
        close = select(job())["legs"]["close"]
        self.assertEqual([s["action"] for s in close], ["BUY", "SELL"])
        self.assertEqual(close[0]["code"], "US.AAPL261204C102000")
    def test_sequence_must_be_two_distinct_legs(self):
        self.assertTrue(legal(select(job())["legs"]["open"]))
        with self.assertRaises(RiskError): legal([])
        with self.assertRaises(RiskError): legal([{"code": "x"}, {"code": "x"}])


if __name__ == "__main__":
    unittest.main(verbosity=2)
