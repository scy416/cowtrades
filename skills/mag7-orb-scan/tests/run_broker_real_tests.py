import copy
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
sys.path.insert(0, os.path.dirname(__file__))
from broker_data import order_row, position_context, realised_from_fills, snapshot
from lifecycle import ACCOUNT_NAME, position, read_tag, text_tag
from risk import validate
from runtime import BrokerError, Runtime
from replay_broker import ReplayBroker
from scan import MAG7, to_et
from risk import timestamp

HERE = os.path.dirname(__file__)
with open(os.path.join(HERE, "fixtures", "friday-20261120-orders.json"), encoding="utf-8") as stream:
    FRIDAY = json.load(stream)
NOW = "2026-11-20T16:36:13Z"


def envelope(data, pagination=None):
    value = {"ret_code": 0, "ret_msg": "success", "data": data}
    if pagination is not None:
        value["pagination"] = pagination
    return value


def accounts():
    return envelope({"accounts": [
        {"account_id": "5838840", "account_title": "US Margin Account [Paper Trading]", "market_id": 100},
        {"account_id": "5829927", "account_title": ACCOUNT_NAME, "market_id": 100}]})


def pages(rows):
    return [{"result": envelope({"orders": rows}, {"has_more": False})}]


def book(rows, positions=None, marks=None):
    return snapshot(accounts(), envelope(copy.deepcopy(FRIDAY["cash_as_of_1636"])),
                    envelope({"positions": positions if positions is not None else []}),
                    pages(copy.deepcopy(rows)), NOW, marks or {},
                    market_clock=FRIDAY["market_clock_as_of_1636"])


class FridayAdapter(unittest.TestCase):
    def test_six_real_orders_map_to_states(self):
        want = {"3412158": ("SELL", "LIMIT", 68, 68, "FILLED", 364.02, 364.06),
                "3412292": ("BUY", "LIMIT", 68, 0, "CANCELLED", 353.14, None),
                "3412521": ("SELL", "LIMIT", 72, 72, "FILLED", 347.84, 347.935),
                "3412522": ("BUY", "LIMIT", 68, 68, "FILLED", 353.14, 353.137),
                "3412527": ("BUY", "LIMIT", 72, 0, "CANCELLED", 337.50, None),
                "3413288": ("BUY", "MARKET", 72, 72, "FILLED", None, 344.09)}
        for row in FRIDAY["orders"]:
            parsed = order_row(row)
            self.assertEqual((parsed["side"], parsed["type"], parsed["quantity"], parsed["filled_quantity"],
                              parsed["state"], parsed["price"], parsed["fill_price"]), want[parsed["order_id"]])
        same_cycle = {o["order_id"]: order_row(o)["state"] for o in FRIDAY["orders_as_of_1636"]}
        self.assertEqual((same_cycle["3412522"], same_cycle["3412527"]), ("WORKING", "WORKING"))
    def test_1636_snapshot_from_real_rows(self):
        snap = book(FRIDAY["orders_as_of_1636"], FRIDAY["positions_as_of_1636"], FRIDAY["quotes_as_of_1636"])
        self.assertEqual((snap["net_assets"], snap["today_realized"], snap["unrealized"]), (100605.057, 0.0, 597.27))
        self.assertEqual(snap["cash_available"], 149807.40)
        self.assertEqual(snap["realised_source"], "fills fifo")
        self.assertEqual(snap["market_clock"], "2026-11-20T16:36:13+00:00")
        self.assertEqual({p["symbol"]: p["entry_order_id"] for p in snap["positions"]},
                         {"US.TSLA": "3412158", "US.AAPL": "3412521"})
    def test_full_day_fifo_realised(self):
        rows = [order_row(r) for r in FRIDAY["orders"]]
        self.assertEqual(realised_from_fills(rows, [], to_et(timestamp(NOW)).date()), 1019.60)
    def test_open_lot_without_position_is_unknown_not_zero(self):
        snap = book(FRIDAY["orders_as_of_1636"])
        self.assertIsNone(snap["today_realized"])
        self.assertEqual(snap["realised_source"], "unavailable")
    def test_broker_contradictions_rejected(self):
        for change in ({"order_status": 5, "dealt_qty": "60"}, {"order_status": 8, "dealt_qty": "68"},
                       {"order_status": 99}, {"qty": "68", "dealt_qty": "69"}):
            row = copy.deepcopy(FRIDAY["orders"][0])
            row.update(change)
            with self.assertRaises(BrokerError):
                order_row(row)
    def test_wrong_account_name_never_selected(self):
        value = copy.deepcopy(accounts())
        value["data"]["accounts"][-1]["account_title"] = "different"
        with self.assertRaises(Exception):
            snapshot(value, envelope(copy.deepcopy(FRIDAY["cash_as_of_1636"])), envelope({"positions": []}),
                     pages([]), NOW)
    def test_position_context_restart_state(self):
        snap = book(FRIDAY["orders_as_of_1636"], FRIDAY["positions_as_of_1636"], FRIDAY["quotes_as_of_1636"])
        tsla = next(p for p in snap["positions"] if p["symbol"] == "US.TSLA")
        context = position_context(snap, tsla)
        self.assertEqual(context["fill"]["time_source"], "broker_order_update")
        self.assertEqual(context["fill"]["price"], 364.06)
        self.assertIsNone(context["management"]["highest_enforced_stop"])
        snap["orders"].append({"order_id": "carried", "symbol": "US.TSLA", "side": "BUY", "type": "LIMIT",
                               "quantity": 68, "filled_quantity": 0, "state": "CANCELLED", "price": 368.0,
                               "text": 'P1:{"p":"bba094ca93b3e424","h":0.02,"s":369.48}', "underlying": "TSLA",
                               "instrument": "STOCK"})
        self.assertEqual(position_context(snap, tsla)["management"]["highest_enforced_stop"], 369.48)


def short_book():
    b = ReplayBroker(now="2026-11-20T15:15:00Z")
    b.set_quote("US.TSLA", 364.34, 364.36)
    b.orders.append({"order_id": "3412158", "symbol": "US.TSLA", "side": "SELL", "type": "LIMIT", "quantity": 68,
                     "filled_quantity": 68, "state": "FILLED", "price": 364.02, "text": 'P1:{"e":"3412158","f":"S"}',
                     "instrument": "STOCK", "underlying": "TSLA", "created_at": b.clock, "fill_price": 364.06,
                     "fill_time": b.clock, "fees": 0})
    b.orders.append({"order_id": "cover-1", "symbol": "US.TSLA", "side": "BUY", "type": "LIMIT", "quantity": 68,
                     "filled_quantity": 0, "state": "WORKING", "price": 353.14,
                     "text": 'P1:{"p":"bba094ca93b3e424","h":0.02}', "instrument": "STOCK",
                     "underlying": "TSLA", "created_at": b.clock, "fees": 0})
    b.orders.append({"order_id": "entry-msft", "symbol": "US.MSFT", "side": "BUY", "type": "LIMIT", "quantity": 10,
                     "filled_quantity": 0, "state": "WORKING", "price": 400.0, "text": 'P1:{"e":"stale","f":"T"}',
                     "instrument": "STOCK", "underlying": "MSFT", "created_at": b.clock, "fees": 0})
    b.positions["US.TSLA"] = {"quantity": 68, "side": "SHORT", "instrument": "STOCK", "underlying": "TSLA",
                              "fill_price": 364.06, "entry_order_id": "3412158"}
    return b


def stock_job():
    j = {"now_utc": "2026-11-20T15:30:00Z",
         "account": {"account_id": "5829927", "account_title": ACCOUNT_NAME, "market_id": 100},
         "no_orders": False, "orders_complete": True, "orders": [], "symbol": "US.TSLA",
         "tick_size": 0.01, "quote": {"bid": 351.0, "ask": 351.02, "ts": "2026-11-20T15:30:00Z"}}
    j.update(position_quantity=68, position_side="LONG", instrument="STOCK", state={},
             first_fill_observation=False,
             fill={"order_id": "3412158", "time": "2026-11-20T15:20:00Z",
                   "time_source": "broker_order_update", "price": 350.0},
             management={"history_complete": True, "bars_since_fill": [], "momentum_fading": False,
                         "strong_fresh_signal": False, "setup_invalidated": False,
                         "highest_enforced_stop": None})
    j["orders"] = [{"order_id": "3412158", "state": "FILLED", "quantity": 68, "filled_quantity": 68,
                    "side": "BUY", "symbol": "US.TSLA", "underlying": "TSLA",
                    "text": text_tag({"e": "intent", "f": "T", "s": 348.0})}]
    return j


class Defects(unittest.TestCase):
    def test_short_cover_target_survives_entry_sweep(self):
        result = Runtime(short_book(), True).run()
        cancels = [e for e in result["events"] if e["action"] == "SUPPRESSED" and e["operation"] == "cancel"]
        self.assertTrue(cancels)
        self.assertEqual(cancels[0]["fields"]["order_id"], "entry-msft")
    def test_market_clock_replaces_skewed_sandbox_clock(self):
        b = ReplayBroker(now="2026-11-20T16:36:13Z")
        b.market_clock = "2026-11-20T16:30:40Z"
        r = Runtime(b, True)
        clock = next(e for e in r.run()["events"] if e["action"] == "CLOCK")
        self.assertEqual(clock["skew_seconds"], -333)
        self.assertTrue(clock["skew_flag"])
        self.assertEqual(clock["source"], "broker market clock")
        self.assertEqual(r.now(), "2026-11-20T16:30:40Z")
    def test_small_skew_not_flagged(self):
        b = ReplayBroker(now="2026-11-20T15:15:00Z")
        b.market_clock = "2026-11-20T15:14:00Z"
        clock = next(e for e in Runtime(b, True).run()["events"] if e["action"] == "CLOCK")
        self.assertEqual((clock["skew_seconds"], clock["skew_flag"]), (-60, False))
    def test_remark_haircut_and_saved_stop_survive_restart(self):
        j = stock_job()
        first = position(j)
        self.assertEqual(first["action"], "SELL_LIMIT")
        j["orders"].append({"order_id": "tp-1", "state": "WORKING", "quantity": 68, "filled_quantity": 0,
                            "side": "SELL", "type": "LIMIT", "symbol": "US.TSLA",
                            "price": first["fields"]["price"], "text": first["fields"]["text"]})
        j["management"]["highest_enforced_stop"] = 350.5
        raised = position(j)
        self.assertEqual(raised["action"], "CANCEL")
        j["orders"][-1]["state"] = "CANCELLED"
        restarted = position(j)
        self.assertEqual(restarted["action"], "SELL_LIMIT")
        self.assertEqual(read_tag(restarted["fields"]["text"])["s"], 350.5)
        j["orders"].append({"order_id": "tp-2", "state": "WORKING", "quantity": 68, "filled_quantity": 0,
                            "side": "SELL", "type": "LIMIT", "symbol": "US.TSLA",
                            "price": restarted["fields"]["price"], "text": restarted["fields"]["text"]})
        restarted = position(j)
        self.assertEqual(restarted["action"], "PROTECTED")
        self.assertEqual(restarted["protection"]["fill_half_spread"], 0.01)
        self.assertEqual(restarted["protection"]["haircut_source"], "resting take-profit remark")
        self.assertGreaterEqual(restarted["protection"]["stop"], 350.5)


def rows_with(**change):
    rows = [{"cycle_id": NOW, "agent": "Scout", "ticker": ticker, "side": "HOLD", "limit_price": None,
             "stop_price": None, "target_price": None, "reason": "no setup"} for ticker in MAG7]
    rows[0].update(change)
    return rows


def proposal(rows):
    return {"text": "\n".join(json.dumps(row) for row in rows), "expected": rows,
            "now_utc": NOW, "position_count": 0, "reconciled": True}


class ProposalValidation(unittest.TestCase):
    def test_quiet_holds_are_valid(self):
        result = validate(proposal(rows_with()))
        self.assertEqual((result["status"], result["quiet"], result["entries"]), ("VALID", True, 0))
    def test_unknown_cycle_rejected(self):
        result = validate(proposal(rows_with(cycle_id="unknown")))
        self.assertEqual(result["status"], "ERROR")
        self.assertIn("cycle_id", result["reason"])
    def test_contradictory_prices_rejected(self):
        result = validate(proposal(rows_with(side="BUY", limit_price=100.0, stop_price=101.0,
                                             target_price=104.0, setup_family="TREND",
                                             assertions={"trend": True})))
        self.assertEqual(result["status"], "ERROR")
        self.assertIn("not ordered", result["reason"])
    def test_wrong_target_multiple_rejected(self):
        result = validate(proposal(rows_with(side="BUY", limit_price=100.0, stop_price=99.0,
                                             target_price=104.0, setup_family="TREND",
                                             assertions={"trend": True})))
        self.assertEqual(result["status"], "ERROR")
        self.assertIn("multiple", result["reason"])
    def test_call_with_stock_prices_rejected(self):
        result = validate(proposal(rows_with(side="CALL", limit_price=1.5, stop_price=1.0,
                                             target_price=2.0, setup_family="TREND",
                                             option={"type": "CALL"})))
        self.assertEqual(result["status"], "ERROR")
        self.assertIn("stock prices", result["reason"])
    def test_consistent_buy_passes(self):
        result = validate(proposal(rows_with(side="BUY", limit_price=100.0, stop_price=99.0,
                                             target_price=102.0, setup_family="TREND",
                                             assertions={"trend": True})))
        self.assertEqual((result["status"], result["entries"], result["quiet"]), ("VALID", 1, False))


if __name__ == "__main__":
    unittest.main(verbosity=2)
