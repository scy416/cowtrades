#!/usr/bin/env python3
import copy
import datetime as dt
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
from phase1 import audit, call_value, candles, planned_breakeven, realized_volatility, rsi, scan, select, window
from risk import RiskError
from scan import MAG7

NOW = "2026-11-20T15:15:00Z"


def bar(end, opening=100, high=101, low=99, close=100, volume=1000):
    return {"end": end.isoformat() if hasattr(end, "isoformat") else end, "open": opening,
            "high": high, "low": low, "close": close, "volume": volume,
            "turnover": volume * (opening + close) / 2}


def sample():
    history15, history5 = [], []
    for days in range(20, 0, -1):
        date = dt.date(2026, 11, 20) - dt.timedelta(days=days)
        if date.weekday() >= 5:
            continue
        start = dt.datetime.combine(date, dt.time(14, 30), dt.timezone.utc)
        history15.extend(bar(start + dt.timedelta(minutes=i * 15)) for i in range(1, 27))
        history5.extend(bar(start + dt.timedelta(minutes=i * 5)) for i in range(1, 79))
    today15 = [bar("2026-11-20T14:45:00Z", 100, 100.9, 99, 100),
               bar("2026-11-20T15:00:00Z", 100, 101, 99.5, 100.8),
               bar(NOW, 100.9, 102.2, 100.8, 102, 3000)]
    start = dt.datetime(2026, 11, 20, 14, 30, tzinfo=dt.timezone.utc)
    today5 = [bar(start + dt.timedelta(minutes=i * 5)) for i in range(1, 10)]
    quote = {"bid": 101.99, "ask": 102.01, "last": 102, "ts": NOW}
    events = {"checked_at": NOW, "sources": ["synthetic-test-event"], "earnings_clear": True,
              "calendar_checked": True, "scheduled_event": False, "headline": "neutral"}
    data = {"quote": quote, "bars_15m": history15 + today15, "bars_5m": history5 + today5,
            "prior_day_low": 99, "stock_tick_size": 0.01, "entries_today": 0, "events": events}
    qqq = {"quote": {"bid": 99.99, "ask": 100.01, "last": 100, "ts": NOW},
           "bars_15m": [bar(start + dt.timedelta(minutes=i * 15)) for i in range(1, 4)]}
    return {"now_utc": NOW, "tickers": {**{t: copy.deepcopy(data) for t in MAG7}, "QQQ": qqq}}


def option_job():
    proposal = scan(sample())[0]
    closes = [100 * math.exp(0.015 * (i % 2)) for i in range(21)]
    return {"now_utc": NOW, "proposal": proposal, "planned_exit_days": 0.2,
            "adjusted_daily_closes": closes, "spot": 102, "risk_free_rate": 0,
            "round_trip_cost_per_share": 0.02,
            "contracts": [{"code": "US.AAPL261204C102000", "underlying": "AAPL", "type": "CALL",
                           "expiry": "2026-12-04", "strike": 102, "bid": 1.50, "ask": 1.54,
                           "ts": NOW, "delta": 0.55, "open_interest": 1000, "standard": True,
                           "multiplier": 100, "iv": 0.24, "iv_unit": "decimal", "tick_size": 0.01}]}


class Scanner(unittest.TestCase):
    def test_trend_breakout(self):
        rows = scan(sample())
        self.assertEqual(len(rows), 7)
        self.assertTrue(all(r["side"] == "BUY" and r["setup_family"] == "TREND" for r in rows))
        self.assertEqual(rows[0]["assertions"]["volume_ratio"], 3)
        self.assertAlmostEqual(rows[0]["assertions"]["relative_strength_pp"], 2)
    def test_weak_qqq_not_veto(self):
        j = sample(); j["tickers"]["QQQ"]["quote"].update(last=99, bid=98.99, ask=99.01)
        row = scan(j)[0]
        self.assertEqual(row["side"], "BUY")
        self.assertTrue(row["assertions"]["qqq_weak"])
    def test_no_volume_no_breakout(self):
        j = sample(); b = j["tickers"]["AAPL"]["bars_15m"][-1]; b.update(volume=1000, turnover=101450)
        self.assertFalse(scan(j)[0]["assertions"]["breakout"])
    def test_volume_boundary(self):
        j = sample(); b = j["tickers"]["AAPL"]["bars_15m"][-1]; b.update(volume=1500, turnover=152175)
        self.assertTrue(scan(j)[0]["assertions"]["breakout"])
    def test_missing_same_time_history_not_invented(self):
        j = sample(); j["tickers"]["AAPL"]["bars_15m"] = j["tickers"]["AAPL"]["bars_15m"][-29:]
        self.assertIsNone(scan(j)[0]["assertions"]["volume_ratio"])
        self.assertFalse(scan(j)[0]["assertions"]["breakout"])
    def test_relative_strength_required(self):
        j = sample(); j["tickers"]["QQQ"]["quote"].update(last=102, bid=101.99, ask=102.01)
        self.assertEqual(scan(j)[0]["side"], "HOLD")
    def test_no_post_or_trigger(self):
        j = sample(); j["now_utc"] = "2026-11-20T15:00:00Z"
        self.assertTrue(all(r["side"] == "HOLD" for r in scan(j)))
    def test_no_chasing(self):
        j = sample(); j["tickers"]["AAPL"]["quote"].update(ask=104, last=104, bid=103.99)
        self.assertEqual(scan(j)[0]["side"], "HOLD")
    def test_fresh_quote_boundary(self):
        j = sample(); j["tickers"]["AAPL"]["quote"]["ts"] = "2026-11-20T15:13:00Z"
        self.assertEqual(scan(j)[0]["side"], "BUY")
        j["tickers"]["AAPL"]["quote"]["ts"] = "2026-11-20T15:12:59Z"
        self.assertEqual(scan(j)[0]["side"], "HOLD")
    def test_future_quote(self):
        j = sample(); j["tickers"]["AAPL"]["quote"]["ts"] = "2026-11-20T15:15:01Z"
        self.assertEqual(scan(j)[0]["side"], "HOLD")
    def test_broken_ohlc(self):
        j = sample(); j["tickers"]["AAPL"]["bars_15m"][-1]["high"] = 99
        self.assertIn("OHLC", scan(j)[0]["reason"])
    def test_wrong_turnover_units(self):
        j = sample(); j["tickers"]["AAPL"]["bars_15m"][-1]["turnover"] *= 100
        self.assertIn("units", scan(j)[0]["reason"])
    def test_gap(self):
        j = sample(); del j["tickers"]["AAPL"]["bars_15m"][-2]
        self.assertEqual(scan(j)[0]["side"], "HOLD")
    def test_duplicate_bar(self):
        j = sample(); j["tickers"]["AAPL"]["bars_15m"].append(j["tickers"]["AAPL"]["bars_15m"][-1])
        self.assertIn("duplicate", scan(j)[0]["reason"])
    def test_future_closed_flag_not_trusted(self):
        j = sample(); b = bar("2026-11-20T15:30:00Z", high=1000); b["closed"] = True
        j["tickers"]["AAPL"]["bars_15m"].append(b)
        self.assertEqual(scan(j)[0], scan(sample())[0])
    def test_rsi_warmup_required(self):
        j = sample(); j["tickers"]["AAPL"]["bars_5m"] = j["tickers"]["AAPL"]["bars_5m"][-99:]
        self.assertIn("100 closed", scan(j)[0]["reason"])
    def test_existing_entry(self):
        j = sample(); j["tickers"]["AAPL"]["entries_today"] = 1
        self.assertEqual(scan(j)[0]["side"], "HOLD")
    def test_negative_headline(self):
        j = sample(); j["tickers"]["AAPL"]["events"]["headline"] = "negative"
        self.assertEqual(scan(j)[0]["side"], "HOLD")
    def test_scheduled_event_not_veto(self):
        j = sample(); j["tickers"]["AAPL"]["events"]["scheduled_event"] = True
        self.assertEqual(scan(j)[0]["side"], "BUY")
    def test_event_provenance_required(self):
        j = sample(); j["tickers"]["AAPL"]["events"]["sources"] = []
        self.assertEqual(scan(j)[0]["side"], "HOLD")
    def test_missing_ticker_seven_outputs(self):
        j = sample(); del j["tickers"]["AAPL"]
        rows = scan(j)
        self.assertEqual(len(rows), 7); self.assertEqual(rows[0]["side"], "HOLD")
    def test_all_clock_units(self):
        expected = scan(sample())
        epoch = int(dt.datetime.fromisoformat(NOW.replace("Z", "+00:00")).timestamp())
        for value in (epoch, epoch * 1000, epoch * 1000000, epoch * 1000000000, str(epoch * 1000), "2026-11-20T23:15:00+08:00"):
            j = sample(); j["now_utc"] = value
            self.assertEqual(scan(j), expected)
    def test_holiday_weekend_cutoffs(self):
        for value in ("2026-11-26T16:00:00Z", "2026-11-21T16:00:00Z", "2026-11-20T20:00:00Z", "2026-11-27T17:00:00Z"):
            self.assertFalse(window(value))
        self.assertTrue(window("2026-11-27T16:59:59Z"))
    def test_rsi_vectors(self):
        self.assertEqual(rsi([100] * 100), 50)
        self.assertEqual(rsi(list(range(100))), 100)
        self.assertEqual(rsi(list(range(100, 0, -1))), 0)
    def test_pullback(self):
        j = sample(); j["now_utc"] = "2026-11-20T15:30:00Z"
        for ticker in MAG7:
            d = j["tickers"][ticker]
            d["quote"].update(ts=j["now_utc"], last=102.2, bid=102.19, ask=102.21)
            d["bars_15m"].append(bar(j["now_utc"], 101.2, 102.4, 101, 102.2))
            for minute in (20, 25, 30): d["bars_5m"].append(bar("2026-11-20T15:%02d:00Z" % minute))
            d["events"]["checked_at"] = j["now_utc"]
        j["tickers"]["QQQ"]["quote"]["ts"] = j["now_utc"]
        j["tickers"]["QQQ"]["bars_15m"].append(bar(j["now_utc"]))
        row = scan(j)[0]
        self.assertEqual(row["side"], "BUY"); self.assertTrue(row["assertions"]["pullback"])
    def test_scalp_reversal_not_low_price_alone(self):
        j = sample(); j["now_utc"] = "2026-11-20T15:30:00Z"
        d = j["tickers"]["AAPL"]
        d["quote"].update(ts=j["now_utc"], last=96.5, bid=96.49, ask=96.51)
        d["bars_15m"][-1] = bar(NOW, 96, 96.2, 94.8, 95.5)
        d["bars_15m"].append(bar(j["now_utc"], 95.5, 96.7, 95, 96.5))
        recent = d["bars_5m"][-99:]
        for i, b in enumerate(recent):
            price = 110 - i * 0.14
            b.update(open=price, high=price+0.5, low=price-0.5, close=price, turnover=price*1000)
        d["bars_5m"] = d["bars_5m"][:-99] + recent
        for minute in (20, 25, 30): d["bars_5m"].append(bar("2026-11-20T15:%02d:00Z" % minute, 96, 97, 95, 96))
        d["events"]["checked_at"] = j["now_utc"]
        q = j["tickers"]["QQQ"]; q["quote"]["ts"] = j["now_utc"]; q["bars_15m"].append(bar(j["now_utc"]))
        row = scan(j)[0]
        self.assertEqual(row["setup_family"], "SCALP", row)
        d["bars_15m"][-1] = bar(j["now_utc"], 95.5, 96, 95, 95.8)
        self.assertEqual(scan(j)[0]["side"], "HOLD")


class Options(unittest.TestCase):
    def test_select_call(self):
        r = select(option_job())
        self.assertEqual(r["selection"], "CALL", r)
        self.assertIsNone(r["proposal"]["limit_price"])
        self.assertLessEqual(r["proposal"]["option"]["breakeven_fraction"], 0.7)
    def test_iv_percent(self):
        j = option_job(); j["contracts"][0].update(iv=24, iv_unit="percent")
        self.assertEqual(select(j)["proposal"]["option"]["iv_decimal"], 0.24)
    def test_missing_iv_not_liquidity(self):
        j = option_job(); del j["contracts"][0]["iv"]
        r = select(j)
        self.assertEqual(r["selection"], "STOCK")
        self.assertNotEqual(r["rejected"][0]["reason"], "liquidity")
    def test_unknown_iv_units(self):
        j = option_job(); del j["contracts"][0]["iv_unit"]
        self.assertEqual(select(j)["selection"], "STOCK")
    def test_put_excluded(self):
        j = option_job(); j["contracts"][0]["type"] = "PUT"
        self.assertEqual(select(j)["selection"], "STOCK")
    def test_wrong_underlying(self):
        j = option_job(); j["contracts"][0]["underlying"] = "QQQ"
        self.assertEqual(select(j)["selection"], "STOCK")
    def test_nonstandard(self):
        j = option_job(); j["contracts"][0]["standard"] = False
        self.assertEqual(select(j)["selection"], "STOCK")
    def test_multiplier(self):
        j = option_job(); j["contracts"][0]["multiplier"] = 10
        self.assertEqual(select(j)["selection"], "STOCK")
    def test_expiry_window(self):
        for expiry in ("2026-11-20", "2026-11-26", "2026-12-18"):
            j = option_job(); j["contracts"][0]["expiry"] = expiry
            self.assertEqual(select(j)["selection"], "STOCK")
    def test_delta_band(self):
        for delta in (0.44, 0.66, -0.55, float("nan"), True):
            j = option_job(); j["contracts"][0]["delta"] = delta
            self.assertEqual(select(j)["selection"], "STOCK")
    def test_oi(self):
        j = option_job(); j["contracts"][0]["open_interest"] = 499
        self.assertEqual(select(j)["selection"], "STOCK")
    def test_spread(self):
        j = option_job(); j["contracts"][0]["ask"] = 2.5
        self.assertEqual(select(j)["selection"], "STOCK")
    def test_stale(self):
        j = option_job(); j["contracts"][0]["ts"] = "2026-11-20T15:12:59Z"
        self.assertEqual(select(j)["selection"], "STOCK")
    def test_rich_iv_smaller_call_not_spread(self):
        j = option_job(); j["contracts"][0]["iv"] = 0.4
        r = select(j)
        self.assertEqual(r["selection"], "CALL", r)
        self.assertTrue(r["proposal"]["option"]["iv_rich_or_event"])
    def test_event_reduction(self):
        j = option_job(); j["proposal"]["events"]["scheduled_event"] = True
        r = select(j)
        self.assertTrue(r["proposal"]["option"]["iv_rich_or_event"])
    def test_expensive_premium_breakeven_reject(self):
        j = option_job(); j["contracts"][0].update(bid=8, ask=8.1)
        r = select(j)
        self.assertEqual(r["selection"], "STOCK")
        self.assertIn("70 percent", r["rejected"][0]["reason"])
    def test_planned_not_expiry_horizon(self):
        r = select(option_job())["proposal"]["option"]
        self.assertGreater(r["expected_expiry_move"], r["expected_planned_move"])
        self.assertNotEqual(r["planned_breakeven"], r["expiry_breakeven"])
    def test_rv_requires_21_closes(self):
        j = option_job(); j["adjusted_daily_closes"] = [100] * 20
        with self.assertRaises(RiskError): select(j)
    def test_scalp_delta_horizon(self):
        j = option_job(); j["proposal"]["setup_family"] = "SCALP"; j["contracts"][0]["delta"] = 0.675
        j["planned_exit_days"] = 30 / 1440
        r = select(j)
        self.assertEqual(r["selection"], "CALL", r)
        self.assertEqual(r["proposal"]["option"]["base_target_gain"], 0.2)
        j["planned_exit_days"] += 0.001
        with self.assertRaises(RiskError): select(j)
    def test_pricer_roundtrip(self):
        value = call_value(100, 100, 0.3, 10, 0.04)
        self.assertAlmostEqual(planned_breakeven(100, 100, 0.3, 10, 0.04, value), 100)
    def test_rv_flat(self): self.assertEqual(realized_volatility([100] * 21, 20), 0)
    def test_empty_chain_explicit_stock(self):
        j = option_job(); j["contracts"] = []
        r = select(j)
        self.assertEqual(r["proposal"], j["proposal"])
    def test_cli_jsonlines_and_error(self):
        script = os.path.join(os.path.dirname(__file__), "..", "scripts", "phase1.py")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "input.json")
            with open(path, "w") as f: json.dump(sample(), f)
            result = subprocess.run([sys.executable, script, "scan", "--input", path], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(result.stdout.splitlines()), 7)
            with open(path, "w") as f: f.write("{bad")
            result = subprocess.run([sys.executable, script, "scan", "--input", path], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertTrue(json.loads(result.stdout)["guard_required"])


class Audit(unittest.TestCase):
    def job(self):
        raw = sample()
        return {"scanner_input": raw, "text": "\n".join(json.dumps(r) for r in scan(raw)),
                "now_utc": NOW, "position_count": 0, "reconciled": True}

    def test_recomputed_entries(self):
        result = audit(self.job())
        self.assertEqual(result["status"], "VALID")
        self.assertEqual(result["entries"], 7)
        self.assertTrue(result["guard_required"])

    def test_changed_number(self):
        j = self.job(); rows = [json.loads(x) for x in j["text"].splitlines()]
        rows[0]["assertions"]["relative_strength_pp"] = -2
        j["text"] = "\n".join(map(json.dumps, rows))
        self.assertEqual(audit(j)["status"], "ERROR")

    def test_changed_boolean_to_number(self):
        j = self.job(); j["text"] = j["text"].replace('"trend": true', '"trend": 1', 1)
        self.assertEqual(audit(j)["status"], "ERROR")

    def test_duplicate_json_key(self):
        j = self.job(); j["text"] = j["text"].replace('"side": "BUY"', '"side":"HOLD","side":"BUY"', 1)
        self.assertEqual(audit(j)["status"], "ERROR")

    def test_stale_proposals(self):
        j = self.job(); j["now_utc"] = "2026-11-20T15:17:01Z"
        self.assertEqual(audit(j)["status"], "ERROR")

    def test_option_recomputed_not_trusted(self):
        j = self.job(); option = option_job()
        rows = [json.loads(x) for x in j["text"].splitlines()]
        rows[0] = select(option)["proposal"]
        j["text"] = "\n".join(map(json.dumps, rows))
        j["option_inputs"] = {"AAPL": option}
        self.assertEqual(audit(j)["status"], "VALID")
        rows[0]["option"]["breakeven_fraction"] = 0.699
        j["text"] = "\n".join(map(json.dumps, rows))
        self.assertEqual(audit(j)["status"], "ERROR")

    def test_adjusted_historical_turnover_not_mixed_with_current_vwap(self):
        j = sample()
        j["tickers"]["AAPL"]["bars_15m"][0]["turnover"] *= 1.005
        self.assertEqual(scan(j)[0]["side"], "BUY")

    def test_nonobject_option_rejected(self):
        j = option_job(); j["contracts"] = [None]
        self.assertEqual(select(j)["selection"], "STOCK")

    def test_contract_identity_mismatch(self):
        j = option_job(); j["contracts"][0]["code"] = "US.MSFT261204C102000"
        self.assertEqual(select(j)["selection"], "STOCK")


class DataFailureRouting(unittest.TestCase):
    def test_missing_data_is_not_quiet(self):
        job = {"now_utc": NOW, "tickers": {}}
        result = audit({"scanner_input": job, "text": "\n".join(map(json.dumps, scan(job))),
                        "now_utc": NOW, "position_count": 0, "reconciled": True})
        self.assertEqual(result["status"], "ERROR")
        self.assertFalse(result["quiet"])
        self.assertTrue(result["guard_required"])

    def test_closed_window_is_not_data_failure(self):
        job = {"now_utc": "2026-11-20T09:50:00Z"}
        rows = scan(job)
        self.assertTrue(all(row["status"] == "CLOSED" for row in rows))
        result = audit({"scanner_input": job, "text": "\n".join(map(json.dumps, rows)),
                        "now_utc": job["now_utc"], "position_count": 0, "reconciled": True})
        self.assertEqual(result["status"], "VALID")
        self.assertTrue(result["quiet"])


if __name__ == "__main__":
    unittest.main()
