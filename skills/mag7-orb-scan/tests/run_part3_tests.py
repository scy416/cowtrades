import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
sys.path.insert(0, os.path.dirname(__file__))
from lifecycle import mode, read_tag, text_tag
from runtime import Runtime
from replay_broker import ReplayBroker
from run_runtime_tests import bundle, broker, entered

AFTER_HOURS = "2026-11-24T23:30:00Z"
OVERNOON = "2026-11-24T20:50:00Z"


class Windows(unittest.TestCase):
    def test_phase_table(self):
        cases = [
            ("2026-11-24T09:30:00Z", "PREMARKET"),
            ("2026-11-24T13:00:00Z", "PREMARKET"),
            ("2026-11-24T14:40:00Z", "MANAGE"),
            ("2026-11-24T15:30:00Z", "ENTRY"),
            ("2026-11-24T20:15:00Z", "MANAGE"),
            ("2026-11-24T20:50:00Z", "OVERNIGHT"),
            ("2026-11-24T21:30:00Z", "EXTENDED"),
            ("2026-11-25T01:30:00Z", "CLOSED"),
            ("2026-11-25T20:50:00Z", "FLATTEN"),
            ("2026-11-27T18:00:00Z", "FLATTEN"),
            ("2026-11-27T15:30:00Z", "ENTRY"),
            ("2026-11-26T16:00:00Z", "CLOSED"),
            ("2026-11-28T16:00:00Z", "CLOSED"),
        ]
        for now, expected in cases:
            self.assertEqual(mode(now), expected, now)


def stock_position():
    b = broker(False)
    result = Runtime(b, no_orders=False).run(lambda: bundle(False))
    if not any(e["action"] == "FIRST_FILL_PROTECTED" for e in result["events"]):
        raise AssertionError(result)
    return b


def ratchet_to(b, price):
    for order in b.orders:
        tag = read_tag(order.get("text")) or {}
        if "p" in tag and "h" in tag:
            order["text"] = text_tag({**tag, "s": price})
    return b


class Overnight(unittest.TestCase):
    def test_trim_to_half_and_hold(self):
        b = ratchet_to(stock_position(), 102.01)
        b.set_quote("US.AAPL", 104.0, 104.02, now=OVERNOON)
        result = Runtime(b, no_orders=False).run()
        self.assertTrue(any(e["action"] == "OVERNIGHT_HOLD" for e in result["events"]), result["events"])
        trim = next(e for e in result["events"] if e["action"] == "OVERNIGHT_TRIM")
        self.assertEqual(trim["trimmed"], 171)
        position = b.snapshot()["positions"][0]
        self.assertEqual(position["quantity"], 171)
        self.assertLessEqual(position["quantity"] * 2, b.orders[0]["quantity"])
        self.assertEqual(b.positions["US.AAPL"]["quantity"], 171)

    def test_unprofitable_position_is_closed(self):
        b = stock_position()
        b.set_quote("US.AAPL", 101.0, 101.02, now=OVERNOON)
        result = Runtime(b, no_orders=False).run()
        self.assertTrue(any(e["action"] == "OVERNIGHT" for e in result["events"]), result["events"])
        self.assertFalse(b.snapshot()["positions"])

    def test_short_is_never_held_overnight(self):
        b, _ = short_entered()
        b.set_quote("US.AAPL", 101.5, 101.52, now=OVERNOON)
        result = Runtime(b, no_orders=False).run()
        overnight = next(e for e in result["events"] if e["action"] == "OVERNIGHT")
        self.assertIn("never held overnight", overnight["reason"])
        self.assertFalse(b.snapshot()["positions"])


class ExtendedHours(unittest.TestCase):
    def test_exit_outside_regular_hours_is_limit_and_reprice_once(self):
        b = stock_position()
        b.exit_limit_fills = False
        b.set_quote("US.AAPL", 90.0, 90.02, now=AFTER_HOURS)
        result = Runtime(b, no_orders=False).run()
        submitted = [c for c in b.captured if c["operation"] == "submit"][2:]
        self.assertTrue(submitted, result["events"])
        self.assertTrue(all(c["type"] == "LIMIT" for c in submitted), submitted)
        self.assertEqual(submitted[0]["side"], "SELL")
        self.assertLess(submitted[0]["price"], 90.0)
        self.assertEqual(len(submitted), 1, submitted)
        self.assertTrue(any(e["action"] == "EXPECTED" and "re-price" in e.get("reason", "") for e in result["events"]))

    def test_no_entry_outside_regular_hours(self):
        b = broker()
        b.set_quote("US.AAPL", 101.99, 102.01, now=AFTER_HOURS)
        b.set_quote("US.AAPL261204C102000", 1.50, 1.54, now=AFTER_HOURS)
        result = Runtime(b, no_orders=False).run(lambda: self.fail("Scout called after hours"))
        self.assertFalse([c for c in b.captured if c["operation"] == "submit"], result["events"])


def short_row():
    return {"cycle_id": "2026-11-24T15:15:00Z", "ticker": "AAPL", "side": "SHORT",
            "limit_price": 101.99, "stop_price": 104.0, "setup_family": "SCALP",
            "assertions": {"qqq_weak": False}}


def short_entered():
    b = broker(False)
    b.set_quote("US.AAPL", 101.99, 102.01, now="2026-11-24T15:15:00Z")
    r = Runtime(b, no_orders=False)
    r.enter(short_row())
    if not any(e["action"] == "FIRST_FILL_PROTECTED" for e in r.events):
        raise AssertionError(r.events)
    return b, r


class ShortSide(unittest.TestCase):
    def test_short_entry_is_a_sell_limit_with_mirrored_target(self):
        b, _ = short_entered()
        entry, target = b.orders[0], b.orders[1]
        self.assertEqual((entry["side"], entry["type"]), ("SELL", "LIMIT"))
        self.assertEqual(entry["state"], "FILLED")
        self.assertEqual((target["side"], target["type"]), ("BUY", "LIMIT"))
        self.assertLess(target["price"], 101.99)
        self.assertEqual(target["state"], "WORKING")
        self.assertEqual(b.snapshot()["positions"][0]["side"], "SHORT")

    def test_short_stop_breach_buys_back_at_market(self):
        b, r = short_entered()
        b.set_quote("US.AAPL", 105.0, 105.02, now="2026-11-24T15:20:00Z")
        result = r.run()
        self.assertFalse(b.snapshot()["positions"], result["events"])
        last = b.captured[-1]
        self.assertEqual((last["side"], last["type"]), ("BUY", "MARKET"))


class RichIv(unittest.TestCase):
    def test_rich_iv_reduces_the_call_and_logs_it(self):
        b = broker()
        row = json.loads(bundle()["text"].splitlines()[0])
        row["option"]["iv_rich_or_event"] = True
        r = Runtime(b, no_orders=False)
        r.enter(row)
        self.assertTrue(any(e["action"] == "RICH_IV" and "reduced call" in e["reason"] for e in r.events), r.events)


class Carry(unittest.TestCase):
    def test_interest_accrues_by_side(self):
        from risk import interest
        positions = [
            {"symbol": "US.AAPL", "quantity": 10, "side": "LONG", "cost_basis": 1020.1, "entry_order_id": "a"},
            {"symbol": "US.MSFT", "quantity": 5, "side": "SHORT", "cost_basis": 2000.0, "entry_order_id": "b"},
        ]
        orders = [
            {"order_id": "a", "fill_time": "2026-11-20T15:15:00Z"},
            {"order_id": "b", "fill_time": "2026-11-20T15:15:00Z"},
        ]
        total, rows = interest(positions, orders, "2026-11-23T14:35:00Z")
        self.assertEqual([r["rate"] for r in rows], [0.048, 0.06])
        self.assertEqual([r["hours"] for r in rows], [71.33, 71.33])
        self.assertAlmostEqual(
            total,
            round(1020.1 * 0.048 * 71.33 / 8760.0, 2) + round(2000.0 * 0.06 * 71.33 / 8760.0, 2),
            places=2,
        )

    def test_carry_reduces_the_pnl_the_gate_reads(self):
        r = Runtime(broker(), no_orders=False)
        r.carry = 13.64
        data, _ = r.gate({"now_utc": "2026-11-23T14:35:00Z", "net_assets": 100000,
                          "today_realized": 100.0, "unrealized": 0.0, "orders": [],
                          "positions": [], "kill": False})
        self.assertEqual(data["today_realized"], 86.36)


def trend_option(symbol="US.AAPL261204C102000", instrument="CALL", quantity=2, fill=1.52, bid=1.80):
    b = ReplayBroker(now=OVERNOON)
    b.set_quote("US.AAPL", 104.0, 104.02)
    b.set_quote(symbol, bid, round(bid + 0.06, 2))
    b.bars[symbol] = [{"end": "2026-11-24T20:45:00Z", "close": bid}]
    b.orders.append({"order_id": "replay-entry", "symbol": symbol, "side": "BUY", "type": "LIMIT",
                     "quantity": quantity, "filled_quantity": quantity, "state": "FILLED", "price": fill,
                     "fill_price": fill, "fill_time": "2026-11-24T15:10:00Z", "created_at": "2026-11-24T15:10:00Z",
                     "instrument": instrument, "underlying": "AAPL", "fees": 0,
                     "text": text_tag({"e": fill, "f": "T", "s": round(fill * 0.65, 2), "g": 0.3})})
    b.positions[symbol] = {"quantity": quantity, "side": "LONG", "instrument": instrument,
                           "underlying": "AAPL", "fill_price": fill, "entry_order_id": "replay-entry"}
    return b


class OvernightCalls(unittest.TestCase):
    def test_call_in_profit_is_held_and_trimmed_to_half(self):
        b = trend_option()
        result = Runtime(b, no_orders=False).run()
        trim = next(e for e in result["events"] if e["action"] == "OVERNIGHT_TRIM")
        self.assertEqual(trim["trimmed"], 1)
        self.assertTrue(any(e["action"] == "OVERNIGHT_HOLD" for e in result["events"]), result["events"])
        position = b.positions["US.AAPL261204C102000"]
        self.assertEqual(position["quantity"], 1)
        self.assertLessEqual(position["quantity"] * 2, 2)
        target = [o for o in b.orders if o["side"] == "SELL" and o["state"] == "WORKING"]
        self.assertEqual(len(target), 1, b.orders)

    def test_call_under_five_days_to_expiry_is_closed(self):
        symbol = "US.AAPL261127C102000"
        b = trend_option(symbol=symbol)
        result = Runtime(b, no_orders=False).run()
        overnight = next(e for e in result["events"] if e["action"] == "OVERNIGHT")
        self.assertIn("under the 5-day minimum", overnight["reason"])
        self.assertFalse(b.snapshot()["positions"])

    def test_put_is_never_held_overnight(self):
        symbol = "US.AAPL261204P102000"
        b = trend_option(symbol=symbol, instrument="PUT")
        result = Runtime(b, no_orders=False).run()
        overnight = next(e for e in result["events"] if e["action"] == "OVERNIGHT")
        self.assertIn("never held overnight", overnight["reason"])
        self.assertFalse(b.snapshot()["positions"])


class PremarketOptionExit(unittest.TestCase):
    def test_premarket_close_is_a_limit_at_the_bid(self):
        symbol = "US.AAPL261204C102000"
        b = trend_option(symbol=symbol, bid=0.90)
        b.set_quote(symbol, 0.90, 0.96, now="2026-11-25T13:00:00Z")
        result = Runtime(b, no_orders=False).run()
        submitted = [c for c in b.captured if c["operation"] == "submit"]
        self.assertTrue(submitted, result["events"])
        self.assertEqual((submitted[0]["side"], submitted[0]["type"], submitted[0]["price"]), ("SELL", "LIMIT", 0.90))
        self.assertEqual(submitted[0]["quantity"], 2)


if __name__ == "__main__":
    unittest.main()
