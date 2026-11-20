#!/usr/bin/env python3
"""Unit tests for the mag7-orb-scan scanner. Run: python3 tests/run_scan_tests.py"""

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
SCAN_PATH = os.path.join(SKILL, "scripts", "scan.py")
sys.path.insert(0, os.path.join(SKILL, "scripts"))

import scan  # noqa: E402

NOW = "2026-11-19T15:20:00Z"  # 10:20 ET, inside the window
# 2026-11-19 is EST. Bars carry their END time: 09:45 ET = 14:45Z,
# 10:00 ET = 15:00Z, 10:15 ET = 15:15Z.
OR_1_END = "2026-11-19T14:45:00Z"
OR_2_END = "2026-11-19T15:00:00Z"
BREAKOUT_END = "2026-11-19T15:15:00Z"


def bar(end, open_, high, low, close, closed=None):
    out = {"end": end, "open": open_, "high": high, "low": low, "close": close}
    if closed is not None:
        out["closed"] = closed
    return out


def ticker_block(or_high=232.40, or_low=230.05, breakout_close=233.20,
                 last=232.90, quote_ts="2026-11-19T15:19:50Z"):
    return {
        "quote": {"last": last, "bid": round(last - 0.01, 2), "ask": round(last + 0.01, 2), "ts": quote_ts},
        "bars_15m": [
            bar(OR_1_END, or_low + 0.10, or_high, or_low, or_low + 0.80),
            bar(OR_2_END, or_low + 0.80, or_high - 0.05, or_low + 0.30, or_high - 0.20),
            bar(BREAKOUT_END, or_high - 0.20, breakout_close + 0.05, or_high - 0.25, breakout_close),
        ],
    }


def payload():
    data = {
        "now_utc": NOW,
        "market_clock_source": "quote_market_state.US",
        "entries_today": {},
        "tickers": {
            scan.FILTER: {
                "quote": {"last": 660.10, "bid": 660.09, "ask": 660.11, "ts": "2026-11-19T15:19:55Z"},
                "open_0930": 659.40,
            }
        },
    }
    for symbol in scan.MAG7:
        data["tickers"][symbol] = ticker_block()
    return data


def run_full(data):
    tmp = tempfile.mkdtemp(prefix="mag7scan-")
    try:
        path = os.path.join(tmp, "input.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        return scan.run(path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_scan(data):
    tmp = tempfile.mkdtemp(prefix="mag7scan-")
    try:
        path = os.path.join(tmp, "input.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        return {row["ticker"]: row for row in scan.run(path)["results"]}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class BaseCase(unittest.TestCase):
    """Fixtures only: no test methods here, so subclasses run only their own cases."""

    def rows(self, mutate=None):
        data = payload()
        if mutate:
            mutate(data)
        return run_scan(data)


class Baseline(BaseCase):
    def test_baseline_passes(self):
        rows = run_scan(payload())
        self.assertTrue(rows["AAPL"]["pass"], rows["AAPL"]["reason"])
        self.assertIsNone(rows["AAPL"]["failed_condition"])
        self.assertAlmostEqual(rows["AAPL"]["or_high"], 232.40, places=6)
        self.assertAlmostEqual(rows["AAPL"]["or_low"], 230.05, places=6)
        self.assertAlmostEqual(rows["AAPL"]["or_width_pct"], 1.0112, places=3)
        self.assertAlmostEqual(rows["AAPL"]["last_15m_close"], 233.20, places=6)
        self.assertEqual(rows["AAPL"]["last_15m_end_et"], "10:15")
        self.assertAlmostEqual(rows["AAPL"]["chase_pct"], 0.2151, places=3)
        self.assertAlmostEqual(rows["AAPL"]["qqq_pct"], 0.1061, places=3)


class ConditionOne(BaseCase):
    def test_before_window(self):
        data = payload()
        data["now_utc"] = "2026-11-19T14:25:00Z"  # 09:25 ET
        row = run_scan(data)["AAPL"]
        self.assertFalse(row["pass"])
        self.assertEqual(row["failed_condition"], 1)
        self.assertIn("before entry window", row["reason"])

    def test_after_window(self):
        data = payload()
        data["now_utc"] = "2026-11-19T21:30:00Z"  # 16:30 ET
        row = run_scan(data)["AAPL"]
        self.assertEqual(row["failed_condition"], 1)
        self.assertIn("after entry window", row["reason"])

    def test_thanksgiving_closed(self):
        now = scan.parse_ts("2026-11-26T15:05:00Z", "t")
        is_open, note = scan.session_state(now)
        self.assertFalse(is_open)
        self.assertIn("calendar", note)

    def test_half_day_window(self):
        inside = scan.parse_ts("2026-11-27T16:30:00Z", "t")  # 11:30 ET
        outside = scan.parse_ts("2026-11-27T17:30:00Z", "t")  # 12:30 ET
        self.assertTrue(scan.session_state(inside)[0])
        self.assertFalse(scan.session_state(outside)[0])
        self.assertIn("12:00", scan.session_state(outside)[1])

    def test_saturday_closed(self):
        is_open, note = scan.session_state(scan.parse_ts("2026-11-21T15:00:00Z", "t"))
        self.assertFalse(is_open)
        self.assertIn("weekend", note)

    def test_boundary_ten_am_is_open(self):
        self.assertTrue(scan.session_state(scan.parse_ts("2026-11-19T15:00:00Z", "t"))[0])
        self.assertTrue(scan.session_state(scan.parse_ts("2026-11-19T20:00:00Z", "t"))[0])


class ConditionTwo(BaseCase):
    def test_no_close_above_or_high(self):
        data = payload()
        data["tickers"]["AAPL"]["bars_15m"][2]["close"] = 232.30
        row = run_scan(data)["AAPL"]
        self.assertEqual(row["failed_condition"], 2)
        self.assertIn("above ORH", row["reason"])

    def test_unclosed_bar_does_not_count(self):
        data = payload()
        data["tickers"]["AAPL"]["bars_15m"][2]["closed"] = False
        row = run_scan(data)["AAPL"]
        self.assertEqual(row["failed_condition"], 2)
        self.assertIn("no closed 15-minute bar", row["reason"])

    def test_close_equal_to_or_high_is_not_a_breakout(self):
        data = payload()
        data["tickers"]["AAPL"]["bars_15m"][2]["close"] = 232.40
        self.assertEqual(run_scan(data)["AAPL"]["failed_condition"], 2)


class ConditionThree(BaseCase):
    def test_too_narrow(self):
        data = payload()
        data["tickers"]["AAPL"] = ticker_block(or_high=232.40, or_low=232.30, breakout_close=232.60, last=232.50)
        row = run_scan(data)["AAPL"]
        self.assertEqual(row["failed_condition"], 3)
        self.assertLess(row["or_width_pct"], 0.4)

    def test_too_wide(self):
        data = payload()
        data["tickers"]["AAPL"] = ticker_block(or_high=232.40, or_low=225.00, breakout_close=233.00, last=232.90)
        row = run_scan(data)["AAPL"]
        self.assertEqual(row["failed_condition"], 3)
        self.assertGreater(row["or_width_pct"], 2.5)

    def test_boundaries_are_inclusive(self):
        high = 250.0
        narrow = ticker_block(or_high=high, or_low=high * (1 - 0.004), breakout_close=high * 1.001,
                              last=high * 1.001)
        wide = ticker_block(or_high=high, or_low=high * (1 - 0.025), breakout_close=high * 1.001,
                            last=high * 1.001)
        for block, label in ((narrow, "4.0%"), (wide, "2.5%")):
            data = payload()
            data["tickers"]["AAPL"] = block
            self.assertTrue(run_scan(data)["AAPL"]["pass"], label)


class ConditionFour(BaseCase):
    def test_chase_too_far(self):
        data = payload()
        data["tickers"]["AAPL"]["quote"]["last"] = 234.80  # 1.03% above ORH
        row = run_scan(data)["AAPL"]
        self.assertEqual(row["failed_condition"], 4)
        self.assertGreater(row["chase_pct"], 1.0)

    def test_chase_exactly_one_percent_passes(self):
        data = payload()
        data["tickers"]["AAPL"]["quote"]["last"] = round(232.40 * 1.010, 2)
        self.assertTrue(run_scan(data)["AAPL"]["pass"])


class ConditionFive(BaseCase):
    def test_qqq_below_open(self):
        data = payload()
        data["tickers"][scan.FILTER]["quote"]["last"] = 659.00
        row = run_scan(data)["AAPL"]
        self.assertEqual(row["failed_condition"], 5)
        self.assertLess(row["qqq_pct"], 0)

    def test_qqq_equal_to_open_fails(self):
        data = payload()
        data["tickers"][scan.FILTER]["quote"]["last"] = 659.40
        self.assertEqual(run_scan(data)["AAPL"]["failed_condition"], 5)


class ConditionSeven(BaseCase):
    def test_second_entry_blocked(self):
        data = payload()
        data["entries_today"] = {"AAPL": 1}
        rows = run_scan(data)
        self.assertEqual(rows["AAPL"]["failed_condition"], 7)
        self.assertTrue(rows["MSFT"]["pass"])


class DataIntegrity(BaseCase):
    def test_stale_quote(self):
        data = payload()
        data["now_utc"] = "2026-11-19T15:28:00Z"
        data["tickers"]["QQQ"]["quote"]["ts"] = data["now_utc"]
        row = run_scan(data)["AAPL"]
        self.assertFalse(row["pass"])
        self.assertIn("stale quote", row["reason"])

    def test_two_minutes_is_still_fresh(self):
        data = payload()
        data["tickers"]["AAPL"]["quote"]["ts"] = "2026-11-19T15:18:00Z"
        self.assertTrue(run_scan(data)["AAPL"]["pass"])

    def test_missing_opening_range_bar_raises(self):
        data = payload()
        del data["tickers"]["AAPL"]["bars_15m"][1]
        with self.assertRaises(scan.ScanError) as caught:
            run_scan(data)
        self.assertIn("10:00", str(caught.exception))

    def test_unclosed_opening_range_bar_raises(self):
        data = payload()
        data["tickers"]["AAPL"]["bars_15m"][0]["closed"] = False
        with self.assertRaises(scan.ScanError):
            run_scan(data)

    def test_closed_is_derived_from_end_time(self):
        data = payload()
        data["tickers"]["AAPL"]["bars_15m"].append(
            bar("2026-11-19T15:30:00Z", 233.20, 240.00, 233.20, 239.00))
        row = run_scan(data)["AAPL"]
        self.assertEqual(row["last_15m_end_et"], "10:15")

    def test_bar_not_on_quarter_hour_raises(self):
        data = payload()
        data["tickers"]["AAPL"]["bars_15m"][2]["end"] = "2026-11-19T15:14:00Z"
        with self.assertRaises(scan.ScanError) as caught:
            run_scan(data)
        self.assertIn("15-minute bar boundary", str(caught.exception))

    def test_missing_ticker_raises(self):
        data = payload()
        del data["tickers"]["TSLA"]
        with self.assertRaises(scan.ScanError) as caught:
            run_scan(data)
        self.assertIn("TSLA", str(caught.exception))

    def test_missing_quote_field_raises(self):
        data = payload()
        del data["tickers"]["META"]["quote"]["ask"]
        with self.assertRaises(scan.ScanError):
            run_scan(data)

    def test_naive_timestamp_raises(self):
        with self.assertRaises(scan.ScanError):
            scan.parse_ts("2026-11-19T15:04:50", "t")

    def test_epoch_milliseconds(self):
        moment = scan.parse_ts(1795015576911, "t")
        self.assertEqual(moment.strftime("%Y-%m-%dT%H:%M:%SZ"), "2026-11-18T15:26:16Z")
        self.assertEqual(scan.to_et(moment).strftime("%H:%M"), "10:26")

    def test_epoch_seconds(self):
        self.assertEqual(scan.parse_ts(1795015576, "t").strftime("%H:%M:%S"), "15:26:16")


class MarketClock(BaseCase):
    """The clock is the market's. The sandbox clock is measured, never obeyed."""

    def test_in_window_clock_is_used(self):
        scan_out = run_full(payload())
        self.assertTrue(scan_out["window_open"])
        self.assertEqual(scan_out["market_clock_utc"], NOW)
        self.assertEqual(scan_out["market_clock_et"], "2026-11-19 10:20:00")
        self.assertEqual(scan_out["market_clock_sgt"], "2026-11-19 23:20:00")
        self.assertEqual(scan_out["market_clock_source"], "quote_market_state.US")
        self.assertIsNone(scan_out["system_clock_utc"])
        self.assertIsNone(scan_out["skew_minutes"])
        self.assertFalse(scan_out["skew_flag"])

    def test_out_of_window_clock_is_used(self):
        data = payload()
        data["now_utc"] = "2026-11-19T21:30:00Z"  # 16:30 ET by the market's own clock
        row = {r["ticker"]: r for r in run_full(data)["results"]}["AAPL"]
        self.assertEqual(row["failed_condition"], 1)
        self.assertIn("after entry window", row["reason"])

    def test_missing_market_clock_refuses_to_scan(self):
        data = payload()
        del data["now_utc"]
        with self.assertRaises(scan.ScanError) as caught:
            run_scan(data)
        self.assertIn("now_utc", str(caught.exception))

    def test_missing_clock_source_refuses_to_scan(self):
        data = payload()
        del data["market_clock_source"]
        with self.assertRaises(scan.ScanError) as caught:
            run_scan(data)
        self.assertIn("market_clock_source", str(caught.exception))

    def test_blank_clock_source_refuses_to_scan(self):
        data = payload()
        data["market_clock_source"] = "   "
        with self.assertRaises(scan.ScanError):
            run_scan(data)

    def test_skewed_system_clock_does_not_change_the_verdict(self):
        data = payload()
        data["system_clock"] = "2026-11-19T15:23:00Z"  # 3 minutes ahead of the market
        scan_out = run_full(data)
        self.assertTrue(scan_out["window_open"])
        self.assertTrue(scan_out["skew_flag"])
        self.assertAlmostEqual(scan_out["skew_minutes"], -3.0, places=1)
        self.assertTrue({r["ticker"]: r for r in scan_out["results"]}["AAPL"]["pass"])

    def test_small_skew_does_not_flag(self):
        data = payload()
        data["system_clock"] = "2026-11-19T15:21:30Z"  # 1.5 minutes ahead
        scan_out = run_full(data)
        self.assertFalse(scan_out["skew_flag"])
        self.assertAlmostEqual(scan_out["skew_minutes"], -1.5, places=1)

    def test_skew_beyond_fifteen_minutes_refuses_to_scan(self):
        data = payload()
        data["system_clock"] = "2026-11-19T15:40:00Z"
        with self.assertRaises(scan.ScanError) as caught:
            run_scan(data)
        self.assertIn("one clock is wrong", str(caught.exception))

    def test_clock_source_printed_on_window_gate(self):
        out = subprocess.run(
            [sys.executable, SCAN_PATH, "--window-only", "--now", NOW,
             "--now-source", "quote_market_state.US", "--system-clock", "2026-11-19T15:23:00Z"],
            capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(out.stdout.startswith("OPEN"))
        self.assertIn("quote_market_state.US", out.stdout)
        self.assertIn("SKEW FLAG", out.stdout)


    def test_process_clock_flag_measures_skew_without_a_second_command(self):
        out = subprocess.run(
            [sys.executable, SCAN_PATH, "--window-only", "--now", "2030-01-01T00:00:00Z",
             "--now-source", "quote_market_state.US", "--system-clock-now"],
            capture_output=True, text=True)
        self.assertEqual(out.returncode, 2)
        self.assertIn("one clock is wrong", out.stderr)

    def test_both_clock_sources_refuse_to_scan(self):
        out = subprocess.run(
            [sys.executable, SCAN_PATH, "--window-only", "--now", NOW,
             "--system-clock", NOW, "--system-clock-now"],
            capture_output=True, text=True)
        self.assertEqual(out.returncode, 2)
        self.assertIn("mutually exclusive", out.stderr)


class CommandLine(BaseCase):
    def test_window_only_open(self):
        out = subprocess.run([sys.executable, SCAN_PATH, "--window-only", "--now", NOW],
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(out.stdout.startswith("OPEN"))

    def test_window_only_closed(self):
        out = subprocess.run([sys.executable, SCAN_PATH, "--window-only", "--now", "2026-11-19T22:00:00Z"],
                             capture_output=True, text=True)
        self.assertTrue(out.stdout.startswith("CLOSED"))

    def test_bad_input_exit_code(self):
        tmp = tempfile.mkdtemp(prefix="mag7scan-")
        try:
            path = os.path.join(tmp, "broken.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("{not json")
            out = subprocess.run([sys.executable, SCAN_PATH, "--input", path],
                                 capture_output=True, text=True)
            self.assertEqual(out.returncode, 2)
            self.assertIn("SCAN INPUT ERROR", out.stderr)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_full_run_writes_json(self):
        tmp = tempfile.mkdtemp(prefix="mag7scan-")
        try:
            path = os.path.join(tmp, "input.json")
            out_path = os.path.join(tmp, "out.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(payload(), handle)
            out = subprocess.run([sys.executable, SCAN_PATH, "--input", path, "--json", out_path],
                                 capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("PASSED: AAPL,", out.stdout)
            with open(out_path, encoding="utf-8") as handle:
                written = json.load(handle)
            self.assertEqual(len(written["results"]), 7)
            self.assertTrue(written["window_open"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def short_block(or_high=232.40, or_low=230.05, breakdown_close=229.00, last=229.20):
    """The mirror fixture: the third bar closes below the opening-range low."""
    return {
        "quote": {"last": last, "bid": round(last - 0.01, 2), "ask": round(last + 0.01, 2),
                  "ts": "2026-11-19T15:19:50Z"},
        "bars_15m": [
            bar(OR_1_END, or_low + 0.10, or_high, or_low, or_low + 0.80),
            bar(OR_2_END, or_low + 0.80, or_high - 0.05, or_low + 0.30, or_high - 0.20),
            bar(BREAKOUT_END, or_high - 0.20, or_high - 0.10, breakdown_close - 0.20, breakdown_close),
        ],
    }


def short_payload(qqq_last=658.00, qqq_open=659.40):
    data = payload()
    data["tickers"][scan.FILTER]["quote"]["last"] = qqq_last
    data["tickers"][scan.FILTER]["open_0930"] = qqq_open
    for symbol in scan.MAG7:
        data["tickers"][symbol] = short_block()
    return data


class ShortSide(BaseCase):
    """The mirror rule: a breakdown below the opening-range low."""

    def test_breakdown_passes_below_qqq_open(self):
        row = run_scan(short_payload())["AAPL"]
        self.assertTrue(row["short"]["pass"], row["short"]["reason"])
        self.assertIsNone(row["short"]["failed_condition"])
        self.assertEqual(row["side"], "SHORT")
        self.assertTrue(row["any_pass"])
        self.assertFalse(row["pass"])  # the long side still fails
        self.assertAlmostEqual(row["short"]["breakdown_close"], 229.00, places=6)
        self.assertAlmostEqual(row["short"]["or_low"], 230.05, places=6)

    def test_qqq_above_open_vetoes_the_short(self):
        row = run_scan(short_payload(qqq_last=660.10))["AAPL"]
        self.assertFalse(row["short"]["pass"])
        self.assertEqual(row["short"]["failed_condition"], 5)
        self.assertEqual(row["side"], "NONE")
        self.assertFalse(row["any_pass"])

    def test_chase_more_than_one_percent_below_orl_is_refused(self):
        data = short_payload()
        for symbol in scan.MAG7:
            data["tickers"][symbol] = short_block(breakdown_close=226.50, last=227.00)
        row = run_scan(data)["AAPL"]
        self.assertFalse(row["short"]["pass"])
        self.assertEqual(row["short"]["failed_condition"], 4)
        self.assertGreater(row["short"]["chase_below_pct"], 1.0)

    def test_width_outside_band_vetoes_the_short(self):
        data = short_payload()
        for symbol in scan.MAG7:
            data["tickers"][symbol] = short_block(or_high=232.40, or_low=225.00, breakdown_close=224.00, last=224.50)
        row = run_scan(data)["AAPL"]
        self.assertEqual(row["short"]["failed_condition"], 3)

    def test_already_entered_today_vetoes_the_short(self):
        data = short_payload()
        data["entries_today"] = {"AAPL": 1}
        row = run_scan(data)["AAPL"]
        self.assertEqual(row["short"]["failed_condition"], 7)

    def test_outside_window_closes_both_sides(self):
        data = short_payload()
        data["now_utc"] = "2026-11-19T21:30:00Z"
        row = run_scan(data)["AAPL"]
        self.assertEqual(row["failed_condition"], 1)
        self.assertEqual(row["short"]["failed_condition"], 1)
        self.assertEqual(row["side"], "NONE")
        self.assertFalse(row["any_pass"])

    def test_no_breakdown_means_the_short_fails_on_two(self):
        row = run_scan(payload())["AAPL"]
        self.assertFalse(row["short"]["pass"])
        self.assertEqual(row["short"]["failed_condition"], 2)


class ClockFormats(BaseCase):
    """--now must accept epoch milliseconds, epoch seconds and ISO-8601."""

    def _window_only(self, now):
        return subprocess.run([sys.executable, SCAN_PATH, "--window-only", "--now", now],
                              capture_output=True, text=True)

    def test_epoch_milliseconds_accepted(self):
        ms = str(int(scan.parse_ts(NOW, "test").timestamp() * 1000))
        self.assertTrue(ms.isdigit() and len(ms) == 13)
        out = self._window_only(ms)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(out.stdout.startswith("OPEN"), out.stdout)
        self.assertIn("2026-11-19T15:20:00Z", out.stdout)

    def test_epoch_seconds_accepted(self):
        seconds = str(int(scan.parse_ts(NOW, "test").timestamp()))
        out = self._window_only(seconds)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("2026-11-19T15:20:00Z", out.stdout)

    def test_iso_accepted(self):
        out = self._window_only(NOW)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("2026-11-19T15:20:00Z", out.stdout)

    def test_numeric_string_is_an_epoch_not_a_clock(self):
        # The live failure: "1795108532128" arrived on the command line and was
        # handed to fromisoformat, which raised and shut every cycle down.
        self.assertEqual(scan.parse_ts("1795108532128", "test"),
                         scan.parse_ts(1795108532128, "test"))
        self.assertEqual(scan.parse_ts("1795108532", "test"),
                         scan.parse_ts(1795108532, "test"))

    def test_numeric_now_utc_in_the_input_file(self):
        data = payload()
        data["now_utc"] = int(scan.parse_ts(NOW, "test").timestamp() * 1000)
        scan_out = run_full(data)
        self.assertTrue(scan_out["window_open"])
        self.assertEqual(scan_out["market_clock_utc"], NOW)

    def test_bad_epoch_refuses_to_scan(self):
        out = self._window_only("0")
        self.assertEqual(out.returncode, 2)
        self.assertIn("must be positive", out.stderr)


class NumericIntegrity(BaseCase):
    def test_all_epoch_units_and_iso_offsets_match(self):
        expected = scan.parse_ts(NOW, "now")
        seconds = int(expected.timestamp())
        for unit in (1, 1000, 1000000, 1000000000):
            for value in (seconds * unit, str(seconds * unit)):
                with self.subTest(value=value):
                    self.assertEqual(scan.parse_ts(value, "now"), expected)
        for value in ("2026-11-19T10:20:00-05:00", "2026-11-19T23:20:00+08:00", NOW.lower()):
            self.assertEqual(scan.parse_ts(value, "now"), expected)

    def test_invalid_epochs_are_refused(self):
        for value in (0, -1, True, None, float("nan"), float("inf"), "NaN", "Infinity"):
            with self.subTest(value=value), self.assertRaises(scan.ScanError):
                scan.parse_ts(value, "now")

    def test_nonfinite_prices_are_refused(self):
        for value in (float("nan"), float("inf"), -float("inf")):
            data = payload()
            data["tickers"]["AAPL"]["quote"]["last"] = value
            with self.subTest(value=value), self.assertRaises(scan.ScanError):
                run_scan(data)

    def test_zero_and_crossed_quotes_are_refused(self):
        for changes in ({"bid": 0}, {"ask": -1}, {"bid": 240, "ask": 230}):
            data = payload()
            data["tickers"]["AAPL"]["quote"].update(changes)
            with self.subTest(changes=changes), self.assertRaises(scan.ScanError):
                run_scan(data)

    def test_future_bar_cannot_override_clock_with_closed_flag(self):
        data = payload()
        data["tickers"]["AAPL"]["bars_15m"][2]["close"] = 232.30
        data["tickers"]["AAPL"]["bars_15m"].append(
            bar("2026-11-19T15:30:00Z", 233, 240, 232, 239, closed=True))
        row = run_scan(data)["AAPL"]
        self.assertFalse(row["pass"])
        self.assertEqual(row["last_15m_end_et"], "10:15")

    def test_chase_uses_unrounded_numbers(self):
        data = payload()
        data["tickers"]["AAPL"]["quote"]["last"] = 232.40 * 1.0100001
        row = run_scan(data)["AAPL"]
        self.assertEqual(row["chase_pct"], 1.0)
        self.assertFalse(row["pass"])
        self.assertEqual(row["failed_condition"], 4)

    def test_invalid_entry_counts_are_refused(self):
        for count in (True, -1, 0.5, "0", None):
            data = payload()
            data["entries_today"]["AAPL"] = count
            with self.subTest(count=count), self.assertRaises(scan.ScanError):
                run_scan(data)

    def test_qqq_freshness_is_checked(self):
        for stamp in ("2026-11-19T15:10:00Z", "2026-11-19T15:21:00Z"):
            data = payload()
            data["tickers"]["QQQ"]["quote"]["ts"] = stamp
            with self.subTest(stamp=stamp), self.assertRaises(scan.ScanError):
                run_scan(data)

    def test_qqq_open_must_be_positive(self):
        data = payload()
        data["tickers"]["QQQ"]["open_0930"] = 0
        with self.assertRaises(scan.ScanError):
            run_scan(data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
