#!/usr/bin/env python3
"""Unit tests for the mag7-orb-scan option selector. Run: python3 tests/run_option_tests.py"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
SCRIPT = os.path.join(SKILL, "scripts", "select_option.py")
sys.path.insert(0, os.path.join(SKILL, "scripts"))

import select_option  # noqa: E402

# 2026-11-20 is a Friday. 10:05 ET = 15:05Z. The 2026-11-27 expiry is 7 days out,
# the 2026-11-20 expiry is 0 days out and must be skipped.
NOW = "2026-11-20T15:05:00Z"
NEXT_WEEK = "2026-11-27"
TODAY_EXPIRY = "2026-11-20"


def contract(code, expiry, kind, strike, bid, ask, delta, oi, ts=NOW, **extra):
    row = {
        "code": code,
        "expiry": expiry,
        "type": kind,
        "strike": strike,
        "bid": bid,
        "ask": ask,
        "delta": delta,
        "open_interest": oi,
        "ts": ts,
    }
    row.update(extra)
    return row


def ladder(kind="CALL", expiry=NEXT_WEEK, base=620.0, step=5.0, deltas=None, spread=0.20,
           oi=3000, prices=None):
    """A run of strikes with a monotone delta ladder, like a real chain.

    Default prices keep every contract under the $1,000 premium cap, so the
    base cases test selection and not the cap."""
    deltas = deltas if deltas is not None else [0.72, 0.66, 0.58, 0.51, 0.43, 0.36, 0.28]
    prices = prices if prices is not None else [9.0, 8.0, 7.0, 6.0, 5.0, 4.0, 3.0]
    rows = []
    for i, (delta, mid) in enumerate(zip(deltas, prices)):
        strike = base + i * step
        code = "US.QQQ%s%s%s" % (expiry.replace("-", "")[2:], "C" if kind == "CALL" else "P", "%08d" % int(strike * 1000))
        rows.append(contract(code, expiry, kind, strike, round(mid - spread / 2, 2),
                             round(mid + spread / 2, 2), delta, oi))
    return rows


def payload(contracts, direction="CALL", **overrides):
    data = {
        "now_utc": NOW,
        "underlying": "QQQ",
        "direction": direction,
        "stock_last": 620.0,
        "contracts": contracts,
    }
    data.update(overrides)
    return data


def run(payload_dict):
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "in.json")
        dst = os.path.join(tmp, "out.json")
        with open(src, "w", encoding="utf-8") as handle:
            json.dump(payload_dict, handle)
        proc = subprocess.run(
            [sys.executable, SCRIPT, "--input", src, "--json", dst],
            capture_output=True, text=True,
        )
        out = None
        if os.path.exists(dst):
            with open(dst, "r", encoding="utf-8") as handle:
                out = json.load(handle)
        return proc, out


class PicksTheFiftyDelta(unittest.TestCase):
    def test_delta_closest_to_half_wins(self):
        proc, out = run(payload(ladder()))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out["decision"], "TRADE")
        self.assertEqual(out["chosen"]["delta"], 0.51)
        self.assertEqual(out["chosen"]["strike"], 635.0)
        self.assertEqual(out["expiry"], NEXT_WEEK)

    def test_limit_is_mid_plus_quarter_spread_and_premium_is_hundred_times(self):
        proc, out = run(payload(ladder()))
        chosen = out["chosen"]
        self.assertEqual(chosen["mid"], 6.0)
        self.assertEqual(chosen["limit"], 6.05)           # 6.00 + 0.25 * 0.20
        self.assertEqual(chosen["premium"], 605.0)        # 6.05 * 100

    def test_limit_stays_below_the_ask(self):
        proc, out = run(payload(ladder()))
        self.assertLess(out["chosen"]["limit"], out["chosen"]["ask"])

    def test_puts_use_the_same_rule(self):
        rows = ladder(kind="PUT", deltas=[-0.28, -0.36, -0.43, -0.51, -0.58, -0.66, -0.72],
                      prices=[3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0])
        proc, out = run(payload(rows, direction="PUT"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out["decision"], "TRADE")
        self.assertEqual(out["chosen"]["delta"], -0.51)
        self.assertEqual(out["chosen"]["type"], "PUT")


class Filters(unittest.TestCase):
    def test_expiry_under_five_days_is_skipped(self):
        early = ladder(expiry=TODAY_EXPIRY)
        late = ladder(expiry=NEXT_WEEK)
        proc, out = run(payload(early + late))
        self.assertEqual(out["decision"], "TRADE")
        self.assertEqual(out["expiry"], NEXT_WEEK)

    def test_no_expiry_far_enough_out_trades_the_stock(self):
        proc, out = run(payload(ladder(expiry=TODAY_EXPIRY)))
        self.assertEqual(out["decision"], "STOCK")
        self.assertIn("calendar days", out["reason"])

    def test_wide_spread_is_dropped(self):
        rows = ladder()
        for row in rows:
            row["bid"] = round(row["bid"] * 0.70, 2)     # ~30% wide
            row["ask"] = round(row["ask"] * 1.30, 2)
        proc, out = run(payload(rows))
        self.assertEqual(out["decision"], "STOCK")
        self.assertIn("spread", out["reason"])

    def test_thin_open_interest_is_dropped(self):
        proc, out = run(payload(ladder(oi=120)))
        self.assertEqual(out["decision"], "STOCK")
        self.assertIn("open interest", out["reason"])

    def test_missing_open_interest_is_not_guessed(self):
        rows = ladder()
        for row in rows:
            row.pop("open_interest")
        proc, out = run(payload(rows))
        self.assertEqual(out["decision"], "STOCK")
        self.assertIn("open interest missing", out["reason"])

    def test_one_sided_quote_is_dropped(self):
        rows = ladder()
        rows[3]["bid"] = 0
        proc, out = run(payload(rows))
        self.assertEqual(out["decision"], "TRADE")
        self.assertNotEqual(out["chosen"]["strike"], 635.0)

    def test_stale_quote_is_dropped(self):
        rows = ladder()
        for row in rows:
            row["ts"] = "2026-11-20T15:00:00Z"            # 5 minutes old
        proc, out = run(payload(rows, max_quote_age_seconds=900))
        self.assertEqual(out["decision"], "TRADE")
        for row in rows:
            row["ts"] = "2026-11-20T14:40:00Z"            # 25 minutes old
        proc, out = run(payload(rows, max_quote_age_seconds=900))
        self.assertEqual(out["decision"], "STOCK")
        self.assertIn("old", out["reason"])

    def test_wrong_type_is_ignored(self):
        proc, out = run(payload(ladder(kind="PUT"), direction="CALL"))
        self.assertEqual(out["decision"], "STOCK")
        self.assertIn("no CALL contracts", out["reason"])


class PremiumCap(unittest.TestCase):
    # A real-shaped QQQ call ladder: the 0.51-delta contract costs $1,505, the
    # next strike out $1,105, then $805 and $505.
    PRICES = [30.0, 25.0, 20.0, 15.0, 11.0, 8.0, 5.0]

    def test_a_contract_inside_the_cap_is_taken_as_is(self):
        proc, out = run(payload(ladder(prices=self.PRICES), max_premium_usd=2000))
        self.assertEqual(out["decision"], "TRADE")
        self.assertEqual(out["chosen"]["delta"], 0.51)
        self.assertEqual(out["chosen"]["premium"], 1505.0)
        self.assertNotIn("stepped out", out["reason"])

    def test_expensive_atm_contract_steps_out_to_a_cheaper_strike(self):
        proc, out = run(payload(ladder(prices=self.PRICES), max_premium_usd=1200))
        self.assertEqual(out["decision"], "TRADE")
        self.assertEqual(out["chosen"]["delta"], 0.43)
        self.assertEqual(out["chosen"]["premium"], 1105.0)
        self.assertIn("stepped out", out["reason"])

    def test_steps_out_again_when_the_first_step_is_still_over(self):
        proc, out = run(payload(ladder(prices=self.PRICES), max_premium_usd=1000))
        self.assertEqual(out["decision"], "TRADE")
        self.assertEqual(out["chosen"]["delta"], 0.36)
        self.assertEqual(out["chosen"]["premium"], 805.0)

    def test_never_steps_out_below_the_delta_floor(self):
        proc, out = run(payload(ladder(prices=self.PRICES), max_premium_usd=700))
        self.assertEqual(out["decision"], "STOCK")
        self.assertIsNone(out["chosen"])
        self.assertIn("over the", out["reason"])

    def test_step_out_does_not_cross_to_a_higher_delta(self):
        # A cheap contract with a HIGHER delta than the chosen one must not be
        # used as the fallback: the rule is one strike further out.
        rows = ladder(deltas=[0.72, 0.66, 0.58, 0.51, 0.43, 0.36, 0.28],
                      prices=[2.0, 2.0, 2.0, 30.0, 11.0, 8.0, 5.0])
        proc, out = run(payload(rows, max_premium_usd=1200))
        self.assertEqual(out["decision"], "TRADE")
        self.assertEqual(out["chosen"]["delta"], 0.43)


class DeltaFallback(unittest.TestCase):
    def test_derives_delta_when_the_chain_omits_it(self):
        rows = ladder()
        for row in rows:
            row["delta"] = None
            row["iv"] = 40.0
        proc, out = run(payload(rows))
        self.assertEqual(out["decision"], "TRADE")
        self.assertEqual(out["chosen"]["delta_source"], "derived")
        self.assertGreater(out["chosen"]["delta"], 0.35)
        self.assertLess(out["chosen"]["delta"], 0.65)

    def test_no_delta_and_no_iv_trades_the_stock(self):
        rows = ladder()
        for row in rows:
            row["delta"] = None
            row["iv"] = None
        proc, out = run(payload(rows))
        self.assertEqual(out["decision"], "STOCK")
        self.assertIn("delta missing", out["reason"])


class MalformedInput(unittest.TestCase):
    def test_missing_contracts_is_exit_2(self):
        proc, out = run({"now_utc": NOW, "direction": "CALL"})
        self.assertEqual(proc.returncode, 2)
        self.assertIn("contracts", proc.stderr)
        self.assertIsNone(out)

    def test_empty_contracts_is_exit_2(self):
        proc, out = run(payload([]))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("empty", proc.stderr)

    def test_bad_direction_is_exit_2(self):
        proc, out = run(payload(ladder(), direction="BUY"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("CALL or PUT", proc.stderr)

    def test_naive_timestamp_is_refused(self):
        proc, out = run(payload(ladder(), now_utc="2026-11-20T15:05:00"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("timezone", proc.stderr)

    def test_epoch_milliseconds_are_accepted(self):
        proc, out = run(payload(ladder(), now_utc=1795187100000))
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_bad_strike_type_is_exit_2(self):
        rows = ladder()
        rows[0]["strike"] = "620"
        proc, out = run(payload(rows))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("strike", proc.stderr)


class RealChain(unittest.TestCase):
    """Fixtures are real quote_market_snapshot output, copied verbatim.

    QQQ 2026-11-27 came from a 16-contract batch on 2026-11-19: every call was
    thin (max OI 300) and every put sat far out of the money, so the honest
    verdict on that chain is the stock. AAPL, taken the same day, has a real
    half-delta contract and is the one that trades. NVDA is the passing case:
    the 150 call and the 150 put both clear delta, open interest and spread.

    Each capture spans several minutes of session time, so the tests raise the
    quote-age limit; the 120-second rule is exercised by Filters instead."""

    QQQ = os.path.join(HERE, "fixtures", "chain-qqq-20261127.json")
    AAPL = os.path.join(HERE, "fixtures", "chain-aapl-20261127.json")
    NVDA = os.path.join(HERE, "fixtures", "chain-nvda-20261127.json")

    @staticmethod
    def load(path):
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)

    def scan(self, path, direction, **overrides):
        fixture = self.load(path)
        data = {
            "now_utc": fixture["now_utc"],
            "underlying": fixture.get("underlying", ""),
            "direction": direction,
            "stock_last": fixture["stock_last"],
            "max_quote_age_seconds": 1200,
            "contracts": fixture["contracts"],
        }
        data.update(overrides)
        return run(data)

    def test_qqq_calls_are_too_thin_to_trade(self):
        proc, out = self.scan(self.QQQ, "CALL")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out["decision"], "STOCK")
        self.assertIn("open interest", out["reason"])

    def test_qqq_puts_all_sit_below_the_delta_band(self):
        proc, out = self.scan(self.QQQ, "PUT")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out["decision"], "STOCK")
        self.assertIn("no contract inside delta", out["reason"])
        kept = [c for c in out["contracts"] if c["verdict"] == "kept"]
        self.assertTrue(kept)
        for row in kept:
            self.assertLess(abs(row["delta"]), 0.40)

    def test_aapl_calls_have_no_contract_left_inside_the_band(self):
        proc, out = self.scan(self.AAPL, "CALL")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out["decision"], "STOCK")
        self.assertIn("no contract inside delta", out["reason"])
        # The 0.543-delta call was the closest to half, and it failed on both
        # thin OI and a 6.06% spread; the 0.611-delta call survived but sits
        # just above the band. Real weeklies on a $348 stock are that wide.
        notes = {row["code"]: row["note"] for row in out["contracts"]}
        self.assertIn("open interest 125 under 500", notes["US.AAPL261127C347500"])
        self.assertIn("spread 6.06% of mid", notes["US.AAPL261127C347500"])

    def test_aapl_puts_are_all_too_wide_or_too_far_out(self):
        proc, out = self.scan(self.AAPL, "PUT")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out["decision"], "STOCK")
        self.assertIn("no contract inside delta", out["reason"])
        for row in out["contracts"]:
            if row["verdict"] == "dropped":
                self.assertTrue("spread" in row["note"] or "open interest" in row["note"], row)

    def test_aapl_short_circuits_to_the_stock_when_the_cap_cannot_be_met(self):
        proc, out = self.scan(self.AAPL, "CALL", max_premium_usd=1)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out["decision"], "STOCK")

    def test_nvda_call_trades_the_150_strike(self):
        proc, out = self.scan(self.NVDA, "CALL")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out["decision"], "TRADE")
        chosen = out["chosen"]
        self.assertEqual(chosen["code"], "US.NVDA261127C150000")
        self.assertEqual(chosen["strike"], 150.0)
        self.assertEqual(chosen["delta"], 0.4738)          # 0.5048 at 149 had OI 150
        self.assertEqual(chosen["limit"], 4.7875)          # 4.775 + 0.25 * 0.05
        self.assertEqual(chosen["premium"], 478.75)
        self.assertNotIn("stepped out", out["reason"])

    def test_nvda_put_trades_the_150_strike(self):
        proc, out = self.scan(self.NVDA, "PUT")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out["decision"], "TRADE")
        chosen = out["chosen"]
        self.assertEqual(chosen["code"], "US.NVDA261127P150000")
        self.assertEqual(chosen["delta"], -0.5307)         # 0.4976 at 149 had OI 240
        self.assertEqual(chosen["limit"], 5.2375)          # 5.225 + 0.25 * 0.05
        self.assertEqual(chosen["premium"], 523.75)

    def test_nvda_call_steps_out_to_the_152_5_when_the_cap_bites(self):
        proc, out = self.scan(self.NVDA, "CALL", max_premium_usd=400)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out["decision"], "TRADE")
        chosen = out["chosen"]
        self.assertEqual(chosen["code"], "US.NVDA261127C152500")
        self.assertEqual(chosen["delta"], 0.3966)
        self.assertEqual(chosen["premium"], 362.5)
        self.assertIn("stepped out", out["reason"])

    def test_nvda_put_steps_out_to_the_148_when_the_cap_bites(self):
        proc, out = self.scan(self.NVDA, "PUT", max_premium_usd=500)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out["decision"], "TRADE")
        self.assertEqual(out["chosen"]["code"], "US.NVDA261127P148000")
        self.assertEqual(out["chosen"]["premium"], 433.75)
        self.assertIn("stepped out", out["reason"])


class TimestampIntegrity(unittest.TestCase):
    def test_all_epoch_units_and_iso_offsets_match(self):
        expected = select_option.parse_ts(NOW, "now")
        seconds = int(expected.timestamp())
        for unit in (1, 1000, 1000000, 1000000000):
            for value in (seconds * unit, str(seconds * unit)):
                with self.subTest(value=value):
                    self.assertEqual(select_option.parse_ts(value, "now"), expected)
        for value in ("2026-11-20T10:05:00-05:00", "2026-11-20T23:05:00+08:00", NOW.lower()):
            self.assertEqual(select_option.parse_ts(value, "now"), expected)

    def test_invalid_epochs_are_refused(self):
        for value in (0, -1, True, None, float("nan"), float("inf"), "NaN", "Infinity"):
            with self.subTest(value=value), self.assertRaises(select_option.OptError):
                select_option.parse_ts(value, "now")

    def test_missing_quote_timestamp_does_not_default_to_now(self):
        rows = ladder()
        for row in rows:
            row.pop("ts")
        proc, out = run(payload(rows))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out["decision"], "STOCK")
        self.assertTrue(all("timestamp missing" in row["note"] for row in out["contracts"]))

    def test_future_quote_is_not_fresh(self):
        rows = ladder()
        for row in rows:
            row["ts"] = "2026-11-20T15:05:01Z"
        proc, out = run(payload(rows))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out["decision"], "STOCK")
        self.assertTrue(all("future" in row["note"] for row in out["contracts"]))

    def test_freshness_boundary(self):
        for stamp, decision in (("2026-11-20T15:03:00Z", "TRADE"),
                                ("2026-11-20T15:02:59Z", "STOCK")):
            rows = ladder()
            for row in rows:
                row["ts"] = stamp
            proc, out = run(payload(rows))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(out["decision"], decision)


if __name__ == "__main__":
    unittest.main(verbosity=2)
