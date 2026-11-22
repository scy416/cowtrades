import copy
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
from broker_data import account, history_bars, numeric, order_pages, order_request, payload, quotes, snapshot
from risk import RiskError, fresh_quote
from runtime import BrokerError, Runtime

with open(os.path.join(os.path.dirname(__file__), "fixtures", "recorded-20261119-20.json"), encoding="utf-8") as stream:
    RECORD = json.load(stream)


def call(name):
    return next(c for c in RECORD["calls"] if c["tool"] == name)


def empty():
    history = call("sim_trade_history_order_list")
    return snapshot(call("sim_trade_account_list")["result"], call("sim_trade_cash_info")["result"],
                    call("sim_trade_position_list")["result"],
                    [{"result": history["result"]}], history["observed_at"])


class Data(unittest.TestCase):
    def test_actual_account_identity(self):
        self.assertEqual(account(call("sim_trade_account_list")["result"])["account_id"], "5829927")
    def test_wrong_account_name_rejected(self):
        job = copy.deepcopy(call("sim_trade_account_list")["result"])
        job["data"]["accounts"][-1]["account_title"] = "different"
        with self.assertRaises(RiskError): account(job)
    def test_flat_broker_null_profit_is_zero_only_with_empty_history(self):
        snap = empty()
        self.assertEqual((snap["net_assets"], snap["today_realized"], snap["unrealized"]), (100000, 0, 0))
        self.assertEqual(snap["cash_available"], 100000)
    def test_margin_buying_power_not_used(self):
        self.assertEqual(call("sim_trade_cash_info")["result"]["data"]["max_power_long"], "200000")
        self.assertEqual(empty()["cash_available"], 100000)
    def test_complete_history_required(self):
        result = copy.deepcopy(call("sim_trade_history_order_list")["result"])
        result["pagination"] = {"has_more": True, "next_key": "opaque"}
        with self.assertRaises(BrokerError): order_pages([{"result": result}])
    def test_cursor_must_be_copied_unchanged(self):
        first = copy.deepcopy(call("sim_trade_history_order_list")["result"])
        first["pagination"] = {"has_more": True, "next_key": "opaque:123"}
        second = call("sim_trade_history_order_list")["result"]
        self.assertEqual(order_pages([{"result": first}, {"request_next_key": "opaque:123", "result": second}]), [])
        with self.assertRaises(BrokerError): order_pages([{"result": first}, {"request_next_key": "123", "result": second}])
    def test_nonempty_unknown_schema_not_assumed_filled(self):
        result = copy.deepcopy(call("sim_trade_history_order_list")["result"])
        result["data"]["orders"] = [{"order_id": "x", "code": "US.AAPL", "trd_side": 1, "order_type": 1,
                                     "qty": "1", "dealt_qty": "0", "order_status": 99, "price": "100"}]
        with self.assertRaisesRegex(BrokerError, "unmapped broker order status"):
            snapshot(call("sim_trade_account_list")["result"], call("sim_trade_cash_info")["result"],
                     call("sim_trade_position_list")["result"], [{"result": result}],
                     call("sim_trade_history_order_list")["observed_at"])
    def test_real_quote_fields_and_timestamps_preserved(self):
        response = call("quote_market_snapshot")
        q = quotes(response["result"])
        self.assertEqual(q["US.AAPL"]["bid"], 350.11)
        self.assertEqual(q["US.AAPL261127C350000"]["ask"], 5.45)
        with self.assertRaisesRegex(RiskError, "stale"):
            fresh_quote(q["US.AAPL261127C350000"], response["observed_at"])
    def test_no_manufactured_tick_or_delta(self):
        q = quotes(call("quote_market_snapshot")["result"])
        self.assertNotIn("tick_size", q["US.AAPL261127C350000"])
        self.assertNotIn("delta", q["US.AAPL261127C350000"])
    def test_real_end_stamped_candles(self):
        c = call("quote_history_kline")
        rows = history_bars(c["result"], 15, c["observed_at"])
        self.assertEqual(len(rows), 26)
        self.assertEqual(rows[0]["end"], "2026-11-19T14:45:00+00:00")
        self.assertEqual(rows[0]["close"], 349.41)
        self.assertEqual(rows[0]["volume"], 3581143)
    def test_numeric_strings_validated_at_boundary(self):
        self.assertEqual(numeric("100000", "nav"), 100000)
        for value in (True, "NaN", "Infinity", "oops", None):
            with self.assertRaises(RiskError): numeric(value, "nav")
    def test_duplicate_keys_and_truncation_rejected(self):
        for value in ('{"ret_code":0,"ret_code":1,"data":{}}', "<persisted-output>file omitted"):
            with self.assertRaises(BrokerError): payload(value)
    def test_nonzero_ret_code_not_empty_success(self):
        with self.assertRaises(BrokerError): payload({"ret_code": 400, "ret_msg": "bad request", "data": {}})
    def test_missing_pagination_not_empty_success(self):
        value = copy.deepcopy(call("sim_trade_history_order_list")["result"])
        value.pop("pagination")
        with self.assertRaises(BrokerError): order_pages([{"result": value}])
    def test_recorded_flat_runtime_no_mutations(self):
        snap = empty()
        class FlatBroker:
            def now(self): return snap["now_utc"]
            def snapshot(self): return copy.deepcopy(snap)
        result = Runtime(FlatBroker(), True).run()
        self.assertFalse(any(e["action"] in ("ORDER", "FILL", "ERROR") for e in result["events"]))
        self.assertTrue(any(e["action"] == "MANAGEMENT_COMPLETE" for e in result["events"]))


class RequestBuilder(unittest.TestCase):
    def setUp(self):
        self.account = account(call("sim_trade_account_list")["result"])
        self.fields = {"symbol": "US.AAPL", "side": "BUY", "order_type": "LIMIT", "quantity": 1,
                       "price": 350.15, "text": 'P1:{"f":"S","s":349}'}
    def test_limit_request_has_exact_account_and_enums(self):
        request = order_request("submit", self.fields, self.account)
        self.assertEqual(request["tool"], "sim_trade_input_order")
        self.assertEqual(request["arguments"], {"acc_id": "5829927", "market": 100, "symbol": "US.AAPL",
                         "order_side": 1, "order_type": 1, "qty": "1", "price": "350.15", "text": self.fields["text"]})
    def test_market_exit_omits_price(self):
        self.fields.update(side="SELL", order_type="MARKET", price=None)
        args = order_request("submit", self.fields, self.account)["arguments"]
        self.assertEqual((args["order_side"], args["order_type"]), (2, 3))
        self.assertNotIn("price", args)
    def test_cancel_preserves_opaque_identity(self):
        request = order_request("cancel", {"order_id": "opaque/001"}, self.account)
        self.assertEqual(request["arguments"]["order_id"], "opaque/001")
    def test_wrong_account_not_routed(self):
        self.account["account_id"] = "5838840"
        with self.assertRaises(RiskError): order_request("submit", self.fields, self.account)
    def test_invalid_quantity_never_rounded(self):
        for qty in (0, -1, 0.5, True, "1"):
            with self.assertRaises(RiskError): order_request("submit", {**self.fields, "quantity": qty}, self.account)
    def test_other_underlying_not_routed(self):
        for symbol in ("US.QQQ", "US.AMD261204C100000", "AAPL", "HK.AAPL"):
            with self.assertRaises(RiskError): order_request("submit", {**self.fields, "symbol": symbol}, self.account)
    def test_price_and_remark_validation(self):
        for changes in ({"price": float("nan")}, {"price": 0}, {"text": "P1:" + "x" * 98}, {"text": None}):
            with self.assertRaises(RiskError): order_request("submit", {**self.fields, **changes}, self.account)
    def test_unknown_mutation_not_routed(self):
        with self.assertRaises(RiskError): order_request("modify", self.fields, self.account)


if __name__ == "__main__":
    unittest.main(verbosity=2)
