#!/usr/bin/env python3
import copy
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
from risk import RiskError, account_gate, manage, merge_state, ratchet, reconcile, size, validate
from scan import MAG7


def account():
    return {"now_utc": "2026-11-20T15:30:00Z", "net_assets": 100000, "today_realized": 0,
            "unrealized": 0, "orders_today": 0, "position_count": 0, "pending_entry_count": 0,
            "kill": False, "ticker": "AAPL", "instrument": "CALL", "setup_family": "TREND",
            "entries_today": 0, "entry": 5, "cash_available": 100000, "name_exposure": 0,
            "qqq_weak": False, "iv_rich_or_event": False, "open_pending_premium": 0}


def position():
    return {"now_utc": "2026-11-20T15:30:00Z", "fill_time": "2026-11-20T15:15:00Z",
            "fill_price": 10, "fill_half_spread": 0.1, "instrument": "CALL", "setup_family": "TREND",
            "quote": {"bid": 12, "ask": 12.2, "ts": "2026-11-20T15:30:00Z"},
            "base_target_gain": 0.4, "bars_since_fill": [{"end": "2026-11-20T15:30:00Z", "close": 12.1}],
            "history_complete": True, "momentum_fading": False, "strong_fresh_signal": False,
            "setup_invalidated": False}


class Limits(unittest.TestCase):
    def test_day_start_reconstruction(self):
        j = account(); j.update(net_assets=98000, today_realized=-1000, unrealized=-1000)
        self.assertEqual(account_gate(j)["day_start_equity"], 100000)

    def test_daily_boundary(self):
        j = account(); j.update(net_assets=92000, today_realized=-8000)
        g = account_gate(j)
        self.assertFalse(g["entries_allowed"])
        self.assertTrue(g["manage_positions"])
        self.assertFalse(g["flatten"])

    def test_daily_recovery_stays_latched_with_state(self):
        j = account(); j.update(net_assets=92000, today_realized=-8000)
        state = account_gate(j)["state"]
        j.update(net_assets=99000, today_realized=-1000, state=state)
        self.assertIn("daily loss latch", account_gate(j)["reasons"])

    def test_next_day_resets_daily_not_floor(self):
        j = account(); j["state"] = {"floor_latch": True, "days": {"2026-11-19": {"day_start_equity": 100000, "daily_loss_latch": True}}}
        result = account_gate(j)
        self.assertNotIn("daily loss latch", result["reasons"])
        self.assertTrue(result["flatten"])

    def test_floor_strict_boundary(self):
        j = account(); j.update(net_assets=75000, today_realized=-25000)
        self.assertFalse(account_gate(j)["flatten"])
        j["net_assets"] = 74999
        self.assertTrue(account_gate(j)["flatten"])

    def test_floor_recovery_latch(self):
        j = account(); j.update(net_assets=74000, today_realized=-26000)
        state = account_gate(j)["state"]
        j.update(net_assets=100000, today_realized=0, state=state)
        self.assertTrue(account_gate(j)["flatten"])

    def test_fallback_discloses_snapshot_only(self):
        j = account(); j.update(net_assets=100000)
        g = account_gate(j)
        self.assertEqual(g["day_start_source"], "broker-derived approximation")
        self.assertTrue(g["entries_allowed"])

    def test_null_realized_is_not_zero(self):
        j = account(); j["today_realized"] = None
        result = account_gate(j)
        self.assertFalse(result["entries_allowed"])
        self.assertTrue(result["manage_positions"])
        self.assertIsNone(result["day_start_equity"])

    def test_missing_pnl_cannot_hide_floor(self):
        j = account(); j.update(net_assets=74000, today_realized=None, unrealized=None)
        self.assertTrue(account_gate(j)["flatten"])

    def test_kill_keeps_management(self):
        j = account(); j["kill"] = True
        self.assertFalse(account_gate(j)["entries_allowed"])
        self.assertTrue(account_gate(j)["manage_positions"])

    def test_order_reserve(self):
        j = account(); j["orders_today"] = 158
        self.assertFalse(account_gate(j)["entries_allowed"])
        j["orders_today"] = 157
        self.assertTrue(account_gate(j)["entries_allowed"])

    def test_larger_exit_reserve(self):
        j = account(); j["position_count"] = 5
        self.assertEqual(account_gate(j)["exit_reserve"], 42)

    def test_positions_and_pending(self):
        j = account(); j.update(position_count=5, pending_entry_count=1)
        self.assertFalse(account_gate(j)["entries_allowed"])

    def test_full_call_size(self): self.assertEqual(size(account())["quantity"], 10)

    def test_half_scalp(self):
        j = account(); j["setup_family"] = "SCALP"
        self.assertEqual(size(j)["quantity"], 5)

    def test_weak_qqq_halves_trend_not_veto(self):
        j = account(); j["qqq_weak"] = True
        self.assertEqual(size(j)["quantity"], 5)

    def test_rich_iv_halves(self):
        j = account(); j["iv_rich_or_event"] = True
        self.assertEqual(size(j)["quantity"], 5)

    def test_total_open_pending_premium(self):
        j = account(); j["open_pending_premium"] = 24900
        self.assertEqual(size(j)["quantity"], 0)

    def test_single_name(self):
        j = account(); j["name_exposure"] = 34500
        self.assertEqual(size(j)["quantity"], 1)

    def test_cash_only_not_buying_power(self):
        j = account(); j["cash_available"] = 499
        self.assertEqual(size(j)["quantity"], 0)

    def test_stock_risk(self):
        j = account(); j.update(instrument="STOCK", entry=100, initial_stop=95)
        self.assertEqual(size(j)["quantity"], 200)
        j["setup_family"] = "SCALP"
        self.assertEqual(size(j)["quantity"], 100)

    def test_one_entry(self):
        j = account(); j["entries_today"] = 1
        self.assertEqual(size(j)["quantity"], 0)

    def test_short_put_qqq_blocked(self):
        for key, value in (("instrument", "PUT"), ("instrument", "SHORT"), ("ticker", "QQQ")):
            j = account(); j[key] = value
            with self.assertRaises(RiskError): size(j)

    def test_nonfinite_bool_bad_count(self):
        for key, value in (("net_assets", float("nan")), ("net_assets", True), ("orders_today", 1.2), ("position_count", -1)):
            j = account(); j[key] = value
            with self.assertRaises(RiskError): account_gate(j)


class Stops(unittest.TestCase):
    def test_twenty_gain_locks_fifteen(self): self.assertAlmostEqual(ratchet(10, 12, 6.5), 11.5)
    def test_ten_gain_breakeven(self): self.assertAlmostEqual(ratchet(10, 11, 6.5), 10)
    def test_initial(self): self.assertAlmostEqual(ratchet(10, 10.99, 6.5), 6.5)
    def test_thirty_boundary_envelope(self):
        self.assertGreaterEqual(ratchet(10, 13, 6.5), ratchet(10, 12.9999, 6.5))
        self.assertAlmostEqual(ratchet(10, 13, 6.5), 12.5)
    def test_ladder_monotonic(self):
        stops = [ratchet(10, i / 100, 6.5) for i in range(1000, 2000)]
        self.assertEqual(stops, sorted(stops))
    def test_proxy_adjustment(self):
        p = manage(position())
        self.assertAlmostEqual(p["high_water_proxy"], 12)
        self.assertAlmostEqual(p["stop"], 11.5)
    def test_fixed_fill_haircut_ignores_current_spread(self):
        j = position(); first = manage(j)
        j["quote"]["ask"] = 12.8
        second = manage(j)
        self.assertEqual(second["high_water_proxy"], first["high_water_proxy"])
        self.assertEqual(second["stop"], first["stop"])
        self.assertEqual(j["fill_half_spread"], 0.1)
    def test_missing_fill_haircut_exits(self):
        j = position(); j.pop("fill_half_spread")
        self.assertEqual(manage(j)["action"], "EXIT")
    def test_persisted_envelope_survives_wider_spread(self):
        j = position(); first = manage(j)
        j["quote"]["ask"] = 12.8; j["highest_enforced_stop"] = first["stop"]
        second = manage(j)
        self.assertEqual(second["stop"], first["stop"])
        self.assertTrue(second["monotonic_verified"])
    def test_sentiment_tightening(self):
        j = position(); j["momentum_fading"] = True
        first = manage(j)
        self.assertAlmostEqual(first["stop"], 11.7)
        j.update(momentum_fading=False, highest_enforced_stop=first["stop"])
        self.assertAlmostEqual(manage(j)["stop"], 11.7)
    def test_scalp_not_ratchet(self):
        j = position(); j.update(setup_family="SCALP", quote={"bid": 11, "ask": 11.2, "ts": j["now_utc"]})
        self.assertEqual(manage(j)["stop"], 8)
    def test_unknown_setup_defaults_scalp(self):
        j = position(); j.pop("setup_family")
        self.assertEqual(manage(j)["setup_family"], "SCALP")
    def test_actual_fill_deadline(self):
        j = position(); j.update(setup_family="SCALP", fill_time="2026-11-20T15:00:00Z", quote={"bid": 10, "ask": 10.1, "ts": j["now_utc"]})
        self.assertEqual(manage(j)["reason"], "30-minute scalp deadline")
    def test_missing_fill_never_blocks_exit(self):
        j = position(); j.pop("fill_time")
        self.assertEqual(manage(j)["action"], "EXIT")
    def test_missing_fill_price_exits(self):
        j = position(); j.pop("fill_price")
        self.assertEqual(manage(j)["action"], "EXIT")
    def test_missing_stock_stop_exits(self):
        j = position(); j.update(instrument="STOCK", setup_family="SCALP")
        self.assertEqual(manage(j)["action"], "EXIT")
    def test_missing_fill_precedes_unknown_stop(self):
        j = position(); j.update(instrument="STOCK"); j.pop("fill_time")
        self.assertEqual(manage(j)["reason"], "actual fill time unavailable")
    def test_missing_history_exits(self):
        j = position(); j["history_complete"] = False
        self.assertEqual(manage(j)["action"], "EXIT")
    def test_target_extension_cap(self):
        j = position(); j.update(strong_fresh_signal=True, existing_target=15)
        self.assertAlmostEqual(manage(j)["target"], 16)
        j["existing_target"] = 16
        self.assertAlmostEqual(manage(j)["target"], 16)
    def test_stock_scalp_target(self):
        j = position(); j.update(instrument="STOCK", setup_family="SCALP", setup_stop=9)
        self.assertAlmostEqual(manage(j)["target"], 10.75)
    def test_future_history_dropped(self):
        j = position(); j["bars_since_fill"].append({"end": "2026-11-20T16:00:00Z", "close": 100})
        self.assertLess(manage(j)["stop"], 12)
    def test_stale_and_crossed_quotes(self):
        for changes in ({"ts": "2026-11-20T15:00:00Z"}, {"ask": 11}):
            j = position(); j["quote"].update(changes)
            with self.assertRaises(RiskError): manage(j)


class Persistence(unittest.TestCase):
    def test_merge_stop_max(self):
        a = {"positions": {"fill-1": {"highest_enforced_stop": 12, "setup_family": "TREND"}}}
        b = {"positions": {"fill-1": {"highest_enforced_stop": 10, "setup_family": "TREND"}}}
        self.assertEqual(merge_state(a, b)["positions"]["fill-1"]["highest_enforced_stop"], 12)
    def test_family_cannot_turn_scalp_to_trend(self):
        a = {"positions": {"fill-1": {"highest_enforced_stop": 8, "setup_family": "SCALP"}}}
        b = {"positions": {"fill-1": {"highest_enforced_stop": 10, "setup_family": "TREND"}}}
        self.assertEqual(merge_state(a, b)["positions"]["fill-1"]["setup_family"], "SCALP")
    def test_only_authorized_state(self):
        with self.assertRaises(RiskError): merge_state({}, {"trades": []})
        with self.assertRaises(RiskError): merge_state({}, {"positions": {"x": {"fill_time": "x"}}})
    def test_conflicting_day_start(self):
        a = {"days": {"2026-11-20": {"day_start_equity": 100000, "daily_loss_latch": False}}}
        b = copy.deepcopy(a); b["days"]["2026-11-20"]["day_start_equity"] = 99000
        with self.assertRaises(RiskError): merge_state(a, b)


class Reconciliation(unittest.TestCase):
    def test_create_one_target(self):
        self.assertEqual(reconcile({"position_quantity": 2, "open_orders": [], "target": 10})["action"], "TARGET")
    def test_existing_target_untouched(self):
        order = {"order_id": "1", "side": "SELL", "type": "LIMIT", "remaining_quantity": 2, "price": 10}
        self.assertEqual(reconcile({"position_quantity": 2, "open_orders": [order], "target": 10})["action"], "NONE")
    def test_cancel_before_exit(self):
        self.assertEqual(reconcile({"position_quantity": 2, "open_orders": [{"order_id": "1"}], "exit_now": True})["action"], "CANCEL")
    def test_unknown_submit_no_retry(self):
        self.assertEqual(reconcile({"position_quantity": 2, "open_orders": [], "submit_unknown": True})["action"], "RECONCILE")
    def test_flat_cancel_stale_target(self):
        self.assertEqual(reconcile({"position_quantity": 0, "open_orders": [{"order_id": "1"}]})["action"], "CANCEL")
    def test_duplicate_order_ids_rejected(self):
        with self.assertRaises(RiskError): reconcile({"position_quantity": 1, "open_orders": [{"order_id": "1"}, {"order_id": "1"}]})


class Validation(unittest.TestCase):
    def job(self):
        rows = [{"agent": "Scout", "ticker": t, "side": "HOLD", "cycle_id": "2026-11-20T15:30:00Z"} for t in MAG7]
        return {"text": "\n".join(map(json.dumps, rows)), "expected": rows, "position_count": 0, "reconciled": True, "now_utc": "2026-11-20T15:30:00Z"}
    def test_valid_quiet(self): self.assertTrue(validate(self.job())["quiet"])
    def test_malformed_always_guard(self):
        j = self.job(); j["text"] += "\n{broken"
        result = validate(j)
        self.assertEqual(result["status"], "ERROR"); self.assertTrue(result["guard_required"])
    def test_missing_ticker_error(self):
        j = self.job(); j["text"] = "\n".join(j["text"].splitlines()[:-1])
        self.assertFalse(validate(j)["quiet"])
    def test_unknown_action_error(self):
        j = self.job(); j["text"] = j["text"].replace("HOLD", "SHORT", 1)
        self.assertEqual(validate(j)["status"], "ERROR")
    def test_numeric_contradiction(self):
        j = self.job(); j["expected"][0]["assertions"] = {"above_orh": False}
        rows = copy.deepcopy(j["expected"]); rows[0]["assertions"]["above_orh"] = True
        j["text"] = "\n".join(map(json.dumps, rows))
        self.assertEqual(validate(j)["status"], "ERROR")
    def test_unknown_positions_not_quiet(self):
        j = self.job(); j["position_count"] = None
        self.assertTrue(validate(j)["guard_required"])
    def test_unreconciled_not_quiet(self):
        j = self.job(); j["reconciled"] = False
        self.assertTrue(validate(j)["guard_required"])
    def test_nan_rejected(self):
        j = self.job(); j["text"] = j["text"].replace('"side": "HOLD"', '"side": "HOLD", "price": NaN', 1)
        self.assertEqual(validate(j)["status"], "ERROR")


if __name__ == "__main__":
    unittest.main()
