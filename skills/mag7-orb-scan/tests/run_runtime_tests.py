import copy
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
sys.path.insert(0, os.path.dirname(__file__))
from phase1 import scan, select
from runtime import Runtime, BrokerError
from replay_broker import ReplayBroker
from run_phase1_tests import sample, option_job, NOW


def bundle(option=True):
    raw = sample()
    for ticker in raw["tickers"]:
        if ticker not in ("AAPL", "QQQ"):
            raw["tickers"][ticker]["entries_today"] = 1
    rows = scan(raw)
    inputs = {}
    if option:
        job = option_job()
        job.pop("proposal")
        rows[0] = select({**job, "proposal": rows[0]})["proposal"]
        inputs["AAPL"] = job
    return {"scanner_input": raw, "option_inputs": inputs, "text": "\n".join(json.dumps(row) for row in rows)}


def broker(option=True):
    b = ReplayBroker()
    b.set_quote("US.AAPL261204C102000", 1.50, 1.54)
    b.set_quote("US.AAPL", 101.99, 102.01)
    return b


def entered(option=True):
    b = broker(option)
    r = Runtime(b, no_orders=False)
    result = r.run(lambda: bundle(option))
    if not any(e["action"] == "FIRST_FILL_PROTECTED" for e in result["events"]):
        raise AssertionError(result)
    return b, result


class Entry(unittest.TestCase):
    def test_management_before_scout(self):
        b = broker(); r = Runtime(b, no_orders=False)
        def scout():
            self.assertTrue(any(e["action"] == "MANAGEMENT_COMPLETE" for e in r.events))
            return bundle()
        result = r.run(scout)
        self.assertFalse(any(e["action"] == "ERROR" for e in result["events"]), result)
        self.assertEqual([c["side"] for c in b.captured if c["operation"] == "submit"], ["BUY", "SELL"])
    def test_full_entry_target_fill_evidence(self):
        b, result = entered()
        event = next(e for e in result["events"] if e["action"] == "FIRST_FILL_PROTECTED")
        for key in ("fill_price", "fill_time", "take_profit_order_id", "initial_stop", "stop", "fill_half_spread", "high_water_proxy"):
            self.assertIn(key, event)
        self.assertAlmostEqual(event["fill_half_spread"], 0.02)
        self.assertEqual(event["take_profit_price"], 1.99)
        self.assertGreaterEqual(event["take_profit_price"], event["target"])
        self.assertEqual(event["take_profit_price"], b.orders[1]["price"])
        self.assertEqual(len(b.positions), 1)
    def test_stock_entry(self):
        b, result = entered(False)
        self.assertEqual(b.orders[0]["symbol"], "US.AAPL")
    def test_partial_fill_cancels_remainder_before_tp(self):
        b = broker(); b.entry_fill_fraction = 0.5
        result = Runtime(b, False).run(lambda: bundle())
        self.assertEqual([x["operation"] for x in b.captured], ["submit", "cancel", "submit"])
        self.assertEqual(b.orders[1]["quantity"], b.orders[0]["filled_quantity"])
    def test_unfilled_entry_is_cancelled(self):
        b = broker(); b.entry_fill_fraction = 0
        Runtime(b, False).run(lambda: bundle())
        self.assertEqual(len(b.orders), 1)
        self.assertEqual(b.orders[0]["state"], "CANCELLED")
    def test_rejected_target_triggers_emergency_market(self):
        b = broker(); b.fail_target = True
        result = Runtime(b, False).run(lambda: bundle())
        self.assertEqual(b.captured[-1]["type"], "MARKET")
        self.assertFalse(b.snapshot()["positions"])
    def test_missing_fill_provenance_exits(self):
        b = broker(); b.missing_fill_time = True
        Runtime(b, False).run(lambda: bundle())
        self.assertEqual(b.captured[-1]["type"], "MARKET")
        self.assertFalse(b.snapshot()["positions"])
    def test_uncertain_submission_never_retried(self):
        b = broker(); b.unknown_submit = True
        result = Runtime(b, False).run(lambda: bundle())
        self.assertTrue(result["uncertain_submission"])
        self.assertEqual(len(b.captured), 1)
    def test_no_order_cloud_mode_has_no_mutations(self):
        b = broker()
        result = Runtime(b, True).run(lambda: bundle())
        self.assertFalse(b.captured)
        self.assertTrue(any(e["action"] == "SUPPRESSED" for e in result["events"]))
    def test_missing_tickets_do_not_block(self):
        b, result = entered()
        self.assertTrue(b.snapshot()["positions"])
    def test_repeated_cycle_does_not_duplicate_entry(self):
        b, result = entered()
        Runtime(b, False).run(lambda: bundle())
        self.assertEqual(sum(o["side"] == "BUY" for o in b.orders), 1)
    def test_cash_broker_quantity_cap(self):
        b = broker(); b.max_quantity = 1
        Runtime(b, False).run(lambda: bundle())
        self.assertEqual(b.orders[0]["quantity"], 1)
    def test_malformed_payload_is_error_not_quiet(self):
        b = broker(); bad = bundle(); bad["text"] = "{"
        result = Runtime(b, False).run(lambda: bad)
        self.assertFalse(result["quiet"])
        self.assertFalse(b.captured)
    def test_assertion_tamper_rejected(self):
        b = broker(); bad = bundle(); rows = [json.loads(x) for x in bad["text"].splitlines()]
        rows[0]["assertions"]["volume_ratio"] = 999
        bad["text"] = "\n".join(json.dumps(x) for x in rows)
        result = Runtime(b, False).run(lambda: bad)
        self.assertFalse(result["quiet"])
        self.assertFalse(b.captured)
    def test_closed_window_skips_scout_expected(self):
        b = broker(); b.clock = "2026-11-20T13:00:00Z"
        result = Runtime(b, False).run(lambda: self.fail("Scout called outside window"))
        self.assertTrue(any(e["action"] == "EXPECTED" for e in result["events"]))
        self.assertFalse(b.captured)


class NativeStops(unittest.TestCase):
    def test_stop_placed_once_and_cancelled_before_exit(self):
        b = broker()
        r = Runtime(b, no_orders=False, native_stops=True)
        r.run(lambda: bundle())
        stops = [o for o in b.orders if o["type"] == "STOP"]
        self.assertEqual(len(stops), 1)
        held = b.positions["US.AAPL261204C102000"]["quantity"]
        self.assertEqual((stops[0]["side"], stops[0]["state"], stops[0]["quantity"]), ("SELL", "WORKING", held))
        self.assertEqual(stops[0]["price"], 0.99)
        request = b.captured[-1]["mcp_request"]
        self.assertEqual((request["tool"], request["arguments"]["order_type"]), ("sim_trade_input_order", 4))
        r.run(lambda: bundle())
        self.assertEqual(len([o for o in b.orders if o["type"] == "STOP"]), 1)
        b.set_quote("US.AAPL261204C102000", 2.2, 2.3)
        r.run(lambda: bundle(), flatten=True)
        self.assertEqual(stops[0]["state"], "CANCELLED")
        self.assertIsNone(r.holding(r.snapshot(), "US.AAPL261204C102000"))
    def test_software_ladder_remains_the_backup(self):
        b = broker()
        Runtime(b, no_orders=False).run(lambda: bundle())
        self.assertEqual([o for o in b.orders if o["type"] == "STOP"], [])
        b.set_quote("US.AAPL261204C102000", 0.9, 0.95)
        r = Runtime(b, no_orders=False)
        r.run(lambda: bundle())
        self.assertTrue(any(e["action"] == "EXIT" for e in r.events))


class Management(unittest.TestCase):
    def test_full_ratchet_and_exit_lifecycle(self):
        b, first = entered(); symbol = b.orders[0]["symbol"]; fill = b.orders[0]["fill_price"]
        stops = []
        for minute, gain in ((30, 0.10), (45, 0.20)):
            value = round(fill * (1 + gain), 6)
            b.set_quote(symbol, value, value + 0.04, f"2026-11-20T15:{minute}:00Z", value + 0.02)
            result = Runtime(b, False).run()
            stops.append(next(e["stop"] for e in result["events"] if e["action"] == "MANAGED"))
        self.assertAlmostEqual(stops[0], fill)
        self.assertAlmostEqual(stops[1], fill * 1.15)
        b.set_quote(symbol, fill * 1.14, fill * 1.14 + 0.04, "2026-11-20T16:00:00Z")
        result = Runtime(b, False).run()
        self.assertFalse(b.snapshot()["positions"])
        self.assertEqual(b.captured[-2]["operation"], "cancel")
        self.assertEqual((b.captured[-1]["side"], b.captured[-1]["type"]), ("SELL", "LIMIT"))
    def test_spread_widening_does_not_lower_ratchet(self):
        b, _ = entered(); symbol = b.orders[0]["symbol"]; fill = b.orders[0]["fill_price"]
        b.set_quote(symbol, fill * 1.2, fill * 1.2 + 0.04, "2026-11-20T15:30:00Z", fill * 1.2 + 0.02)
        one = Runtime(b, False).run()
        b.quotes[symbol]["ask"] += 1
        two = Runtime(b, False).run()
        a = next(e for e in one["events"] if e["action"] == "MANAGED")
        z = next(e for e in two["events"] if e["action"] == "MANAGED")
        self.assertEqual(a["stop"], z["stop"])
    def test_pending_cancel_does_not_allow_second_sell(self):
        b, _ = entered(); symbol = b.orders[0]["symbol"]
        b.set_quote(symbol, 0.5, 0.54); b.cancel_pending = True
        result = Runtime(b, False).run()
        self.assertEqual(len(b.orders), 2)
        self.assertFalse(result["quiet"])
    def test_target_fills_during_cancel_no_second_sell(self):
        b, _ = entered(); symbol = b.orders[0]["symbol"]
        b.set_quote(symbol, 0.5, 0.54); b.cancel_fill_quantity = b.orders[1]["quantity"]
        Runtime(b, False).run()
        self.assertFalse(b.snapshot()["positions"])
        self.assertEqual(len(b.orders), 2)
    def test_partial_target_fill_exits_remainder(self):
        b, _ = entered(); symbol = b.orders[0]["symbol"]
        b.set_quote(symbol, 0.5, 0.54); b.cancel_fill_quantity = 1
        Runtime(b, False).run()
        self.assertEqual(b.orders[-1]["quantity"], b.orders[0]["quantity"] - 1)
    def test_missing_protection_remark_rebuilt_from_current_spread(self):
        from lifecycle import read_tag
        b, _ = entered(); b.orders[1]["text"] = None
        b.quotes[b.orders[0]["symbol"]].update(bid=1.60, ask=1.70)
        result = Runtime(b, False).run()
        self.assertEqual(read_tag(b.orders[-1]["text"])["h"], 0.05)
        self.assertAlmostEqual(next(e for e in result["events"] if e["action"] == "MANAGED")["high_water_proxy"], 1.48)
        self.assertTrue(b.snapshot()["positions"])
    def test_management_survives_malformed_scout(self):
        b, _ = entered(); symbol = b.orders[0]["symbol"]; b.set_quote(symbol, 0.5, 0.54)
        bad = bundle(); bad["text"] = "not JSON"
        result = Runtime(b, False).run(lambda: bad)
        self.assertFalse(b.snapshot()["positions"])
        self.assertFalse(result["quiet"])
    def test_floor_flattens_before_any_scout(self):
        b, _ = entered(); b.forced_nav = 74999
        result = Runtime(b, False).run(lambda: self.fail("floor must prevent Scout"))
        self.assertTrue(result["floor_latched_this_session"])
        self.assertFalse(b.snapshot()["positions"])
    def test_flatten_limit_retry_market(self):
        b, _ = entered(); b.exit_limit_fills = False
        result = Runtime(b, False).run(flatten=True)
        exits = [c for c in b.captured[2:] if c["operation"] == "submit"]
        self.assertEqual([c["type"] for c in exits], ["LIMIT", "LIMIT", "MARKET"])
        self.assertFalse(b.snapshot()["positions"])
    def test_flatten_works_without_position_context(self):
        b, _ = entered()
        b.position_context = lambda *_: (_ for _ in ()).throw(AssertionError("must not inspect setup during flatten"))
        Runtime(b, False).run(flatten=True)
        self.assertFalse(b.snapshot()["positions"])
    def test_stocks_exit_market_after_confirmed_cancel(self):
        b, _ = entered(False)
        Runtime(b, False).run(flatten=True)
        self.assertEqual(b.captured[-1]["type"], "MARKET")
    def test_unrelated_pending_entry_does_not_skip_position_management(self):
        b, _ = entered()
        pending = copy.deepcopy(b.orders[0])
        pending.update(order_id="pending-msft", symbol="US.MSFT", underlying="MSFT", instrument="STOCK",
                       filled_quantity=0, state="WORKING")
        b.orders.append(pending)
        b.cancel_pending = True
        result = Runtime(b, False).run()
        self.assertTrue(any(e["action"] == "MANAGED" and e["symbol"] == b.orders[0]["symbol"] for e in result["events"]))
        self.assertFalse(next(e["success"] for e in result["events"] if e["action"] == "MANAGEMENT_COMPLETE"))
    def test_partial_fills_keep_first_fill_deadline(self):
        b = broker()
        b.entry_fill_fraction = 0.5
        oid = b.submit("US.AAPL", "BUY", "LIMIT", 2, 102.01, 'P1:{"f":"S","s":101}')
        original = b.clock
        b.clock = "2026-11-20T15:30:00Z"
        b._fill(b.orders[0], 1, 102.01)
        self.assertEqual(b.orders[0]["order_id"], oid)
        self.assertEqual(b.orders[0]["fill_time"], original)
    def test_managed_open_position_is_not_quiet(self):
        b, _ = entered()
        result = Runtime(b, False).run()
        self.assertFalse(result["quiet"])
    def test_suppressed_entry_is_not_quiet(self):
        result = Runtime(broker(), True).run(lambda: bundle())
        self.assertFalse(result["quiet"])
    def test_closed_market_exit_not_submitted_or_retried(self):
        b, _ = entered()
        b.clock = "2026-11-20T21:01:00Z"
        before = sum(c["operation"] == "submit" for c in b.captured)
        result = Runtime(b, False).run(flatten=True)
        self.assertEqual(sum(c["operation"] == "submit" for c in b.captured), before)
        self.assertTrue(any(e["action"] == "EXPECTED" for e in result["events"]))
        self.assertTrue(b.snapshot()["positions"])
        self.assertFalse(result["quiet"])
    def test_halfday_and_holiday_submission_windows(self):
        from lifecycle import regular_session
        for now in ("2026-11-26T15:15:00Z", "2026-11-27T18:00:00Z", "2026-11-21T15:15:00Z", "2026-11-20T14:29:59Z"):
            self.assertFalse(regular_session(now))
        for now in ("2026-11-20T14:30:00Z", "2026-11-27T17:59:59Z"):
            self.assertTrue(regular_session(now))
    def test_daily_loss_does_not_block_flatten(self):
        b, _ = entered(); b.forced_nav = 90000; b.realized = -10000
        Runtime(b, False).run(flatten=True)
        self.assertFalse(b.snapshot()["positions"])
    def test_scalp_exits_at_thirty_minutes_after_first_fill(self):
        b = broker()
        symbol = "US.AAPL261204C102000"
        b.submit(symbol, "BUY", "LIMIT", 1, 1.53, 'P1:{"f":"S","g":0.2}')
        self.assertTrue(Runtime(b, False).protect(symbol, first_fill=b.quote(symbol)))
        b.set_quote(symbol, 1.50, 1.54, "2026-11-20T15:44:59Z")
        before = Runtime(b, False).run()
        self.assertTrue(b.snapshot()["positions"])
        self.assertTrue(any(e["action"] == "MANAGED" for e in before["events"]))
        b.set_quote(symbol, 1.50, 1.54, "2026-11-20T15:45:00Z")
        after = Runtime(b, False).run()
        self.assertFalse(b.snapshot()["positions"])
        actions = [e["action"] for e in after["events"]]
        self.assertLess(actions.index("CANCEL_CONFIRMED"), actions.index("ORDER"))
        self.assertEqual(b.captured[-1]["type"], "LIMIT")
    def test_cancel_rejection_does_not_skip_unrelated_management(self):
        b, _ = entered()
        pending = copy.deepcopy(b.orders[0])
        pending.update(order_id="pending-msft", symbol="US.MSFT", underlying="MSFT", instrument="STOCK",
                       filled_quantity=0, state="WORKING")
        b.orders.append(pending)
        def reject_cancel(order_id):
            raise BrokerError("cancellation request rejected", "REQUEST")
        b.cancel = reject_cancel
        result = Runtime(b, False).run()
        self.assertTrue(any(e["action"] == "MANAGED" for e in result["events"]))
        self.assertFalse(next(e["success"] for e in result["events"] if e["action"] == "MANAGEMENT_COMPLETE"))
        self.assertFalse(result["quiet"])
    def test_expected_broker_rejection_is_not_retried_or_logic_error(self):
        b = broker()
        calls = []
        def reject_submit(**fields):
            calls.append(fields)
            raise BrokerError("market closed at broker", "EXPECTED")
        b.submit = reject_submit
        result = Runtime(b, False).run(lambda: bundle())
        self.assertEqual(len(calls), 1)
        self.assertTrue(any(e["action"] == "EXPECTED" for e in result["events"]))
        self.assertFalse(any(e["action"] == "ERROR" for e in result["events"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
