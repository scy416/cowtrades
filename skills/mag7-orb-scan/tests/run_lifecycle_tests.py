import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
from lifecycle import ACCOUNT_NAME, entry, mode, order_key, position, read_tag, stop_plan, text_tag
from risk import RiskError

NOW = "2026-11-20T15:30:00Z"


def base():
    return {"now_utc": NOW, "account": {"account_id": "5829927", "account_title": ACCOUNT_NAME, "market_id": 100},
            "no_orders": False, "orders_complete": True, "orders": [], "symbol": "US.AAPL261204C102000",
            "tick_size": 0.01, "quote": {"bid": 10, "ask": 10.2, "ts": NOW}}


def buy_job():
    j = base()
    j.update(audit_valid=True, management_complete=True, max_cash_buy_quantity=20, cycle_id=NOW, base_target_gain=0.4)
    j["sizing"] = {"net_assets": 100000, "today_realized": 0, "unrealized": 0, "orders_today": 0,
                   "position_count": 0, "pending_entry_count": 0, "kill": False, "ticker": "AAPL",
                   "instrument": "CALL", "setup_family": "TREND", "entries_today": 0, "entry": 10.15,
                   "cash_available": 100000, "name_exposure": 0, "qqq_weak": False,
                   "iv_rich_or_event": False, "open_pending_premium": 0}
    return j


def held_job():
    j = base()
    j.update(position_quantity=2, position_side="LONG", instrument="CALL", state={}, first_fill_observation=True,
             fill={"order_id": "entry-1", "time": NOW, "time_source": "broker_fill", "price": 10},
             fill_quote=copy.deepcopy(j["quote"]),
             management={"history_complete": True, "bars_since_fill": [], "momentum_fading": False,
                         "strong_fresh_signal": False, "setup_invalidated": False})
    j["orders"] = [{"order_id": "entry-1", "state": "FILLED", "quantity": 2, "filled_quantity": 2,
                    "side": "BUY", "symbol": j["symbol"], "underlying": "AAPL",
                    "text": text_tag({"e": "intent-1", "f": "T", "g": 0.4})}]
    return j


def add_order(j, result, oid="target-1"):
    f = result["fields"]
    o = {"order_id": oid, "state": "WORKING", "quantity": f["quantity"], "filled_quantity": 0,
         "side": "SELL", "type": "LIMIT", "symbol": f["symbol"], "price": f["price"], "text": f["text"]}
    j["orders"].append(o)
    return o


def protected():
    j = held_job()
    target = add_order(j, position(j))
    j["first_fill_observation"] = False
    return j, target


class EntryPath(unittest.TestCase):
    def test_entry_limit_and_risk_quantity(self):
        p = entry(buy_job())
        self.assertEqual((p["action"], p["fields"]["quantity"]), ("BUY_LIMIT", 4))
        self.assertEqual(p["account"], {"acc_id": 5829927, "market": 100})
        self.assertLessEqual(len(p["fields"]["text"].encode()), 100)
    def test_cash_only_broker_cap(self):
        j = buy_job(); j["max_cash_buy_quantity"] = 1
        self.assertEqual(entry(j)["fields"]["quantity"], 1)
    def test_first_manage_and_audit(self):
        for field in ("audit_valid", "management_complete"):
            j = buy_job(); j[field] = False
            self.assertEqual(entry(j)["action"], "HOLD")
    def test_repeated_intent_never_resubmitted(self):
        j = buy_job(); p = entry(j)
        j["orders"] = [{"order_id": "old", "state": "CANCELLED", "quantity": 4, "filled_quantity": 0,
                        "text": p["fields"]["text"]}]
        self.assertEqual(entry(j)["action"], "HOLD")
    def test_uncertain_submission_no_retry(self):
        j = buy_job(); j["submit_unknown"] = True
        self.assertEqual(entry(j)["action"], "RECONCILE")
    def test_no_order_mode(self):
        j = buy_job(); j["no_orders"] = True
        self.assertEqual(entry(j)["action"], "SUPPRESSED")
    def test_wrong_account(self):
        j = buy_job(); j["account"]["account_id"] = "5838840"
        with self.assertRaises(RiskError): entry(j)
    def test_directional_put_rejected(self):
        j = buy_job(); j["symbol"] = j["symbol"].replace("C102000", "P102000")
        with self.assertRaises(RiskError): entry(j)
    def test_order_budget_blocks_entry_not_management(self):
        j = buy_job(); j["sizing"]["orders_today"] = 199
        self.assertEqual(entry(j)["action"], "HOLD")
        held, target = protected(); held["flatten"] = True
        self.assertEqual(position(held)["action"], "CANCEL")


class ProtectionPath(unittest.TestCase):
    def test_entry_fill_target_confirm_without_memory(self):
        j = held_job(); result = position(j)
        self.assertEqual(result["action"], "SELL_LIMIT")
        self.assertEqual(result["fields"]["price"], 14)
        self.assertEqual(read_tag(result["fields"]["text"])["h"], 0.1)
        add_order(j, result)
        j.pop("state")
        final = position(j)
        self.assertEqual(final["action"], "PROTECTED")
        self.assertEqual(final["take_profit_order_id"], "target-1")
        self.assertEqual(final["protection"]["initial_stop"], 6.5)
    def test_pending_entry_cancel_then_protect_actual_partial(self):
        j = held_job(); j["position_quantity"] = 1
        buy = j["orders"][0]; buy.update(state="PARTIAL", filled_quantity=1)
        self.assertEqual(position(j)["action"], "CANCEL")
        buy["state"] = "PENDING_CANCEL"
        self.assertEqual(position(j)["action"], "RECONCILE")
        buy["state"] = "CANCELLED"
        self.assertEqual(position(j)["fields"]["quantity"], 1)
    def test_stop_cancel_confirm_race_then_exit_remaining_only(self):
        j, target = protected(); j["quote"].update(bid=6.4, ask=6.6)
        self.assertEqual(position(j)["action"], "CANCEL")
        target["state"] = "PENDING_CANCEL"
        self.assertEqual(position(j)["action"], "RECONCILE")
        target.update(state="CANCELLED", filled_quantity=1); j["position_quantity"] = 1
        result = position(j)
        self.assertEqual((result["action"], result["fields"]["quantity"]), ("SELL_LIMIT", 1))
    def test_target_filled_during_cancel_no_second_sell(self):
        j, target = protected(); target.update(state="FILLED", filled_quantity=2); j["position_quantity"] = 0
        self.assertEqual(position(j)["action"], "FLAT")
    def test_matching_partial_target_is_not_duplicated(self):
        j, target = protected(); target.update(state="PARTIAL", filled_quantity=1); j["position_quantity"] = 1
        self.assertEqual(position(j)["action"], "PROTECTED")
    def test_two_existing_sells_cancel_before_replacement(self):
        j, target = protected(); other = copy.deepcopy(target); other["order_id"] = "target-2"; j["orders"].append(other)
        self.assertEqual(position(j)["action"], "CANCEL")
    def test_missing_fill_time_exits_without_ticket_gate(self):
        j = held_job(); j["fill"].pop("time")
        self.assertEqual(position(j)["action"], "SELL_MARKET")
    def test_order_creation_time_is_not_fill_time(self):
        j = held_job(); j["fill"]["time_source"] = "order_creation"
        self.assertEqual(position(j)["action"], "SELL_MARKET")
    def test_missing_state_does_not_block_protection(self):
        j = held_job(); j.pop("state")
        self.assertEqual(position(j)["action"], "SELL_LIMIT")
    def test_original_haircut_read_from_broker_remark_after_restart(self):
        j, target = protected(); j["quote"]["ask"] = 11
        result = position(j)
        self.assertEqual(result["action"], "PROTECTED")
        self.assertEqual(result["protection"]["fill_half_spread"], 0.1)
    def test_unreadable_haircut_rebuilt_from_current_spread(self):
        j, target = protected(); target["text"] = None
        self.assertEqual(position(j)["action"], "CANCEL")
        target["state"] = "CANCELLED"
        result = position(j)
        self.assertEqual(result["action"], "SELL_LIMIT")
        self.assertEqual(result["protection"]["haircut_source"], "current spread approximation")
        self.assertEqual(read_tag(result["fields"]["text"])["h"], 0.1)
    def test_memory_store_is_not_an_input(self):
        j, target = protected(); j["state"] = {"untrusted": "ignored"}
        self.assertEqual(position(j)["action"], "PROTECTED")
    def test_unmapped_status_never_assumes_cancelled(self):
        j, target = protected(); target["state"] = 99
        with self.assertRaises(RiskError): position(j)
    def test_incomplete_orders_never_place_second_sell(self):
        j = held_job(); j["orders_complete"] = False
        with self.assertRaises(RiskError): position(j)
    def test_legacy_short_closed_by_buy(self):
        j = held_job(); j["position_side"] = "SHORT"; j["instrument"] = "STOCK"
        self.assertEqual(position(j)["action"], "BUY_MARKET")
    def test_legacy_put_is_closed(self):
        j = held_job(); j["instrument"] = "PUT"
        self.assertEqual(position(j)["action"], "SELL_MARKET")
    def test_no_store_write_required(self):
        j, target = protected(); j["state_write_verified"] = False
        self.assertEqual(position(j)["action"], "PROTECTED")
    def test_unknown_setup_defaults_to_scalp(self):
        j = held_job(); j["orders"][0]["text"] = None
        result = position(j)
        self.assertEqual(result["protection"]["setup_family"], "SCALP")
        self.assertEqual(result["fields"]["price"], 12)
    def test_scalp_exits_after_thirty_minutes(self):
        j, target = protected(); j["orders"][0]["text"] = text_tag({"f": "S"})
        j["now_utc"] = "2026-11-20T16:00:00Z"; j["quote"]["ts"] = j["now_utc"]
        self.assertEqual(position(j)["action"], "CANCEL")


class StopPersistence(unittest.TestCase):
    def ratchet_job(self):
        j = held_job()
        j["quote"].update(bid=10.5, ask=10.7)
        j["management"] = {"history_complete": True, "bars_since_fill": [{"end": NOW, "close": 11.1}],
                           "momentum_fading": False, "strong_fresh_signal": False, "setup_invalidated": False}
        return j
    def test_resting_target_remark_carries_the_enforced_stop(self):
        result = position(self.ratchet_job())
        self.assertEqual(result["action"], "SELL_LIMIT")
        self.assertEqual(result["protection"]["highest_enforced_stop"], 10)
        self.assertEqual(read_tag(result["fields"]["text"])["s"], 10)
    def test_stop_is_recovered_from_remarks_after_restart(self):
        j = self.ratchet_job(); add_order(j, position(j))
        j.pop("state"); j["management"].pop("highest_enforced_stop", None)
        j["management"]["highest_enforced_stop"] = 10
        result = position(j)
        self.assertEqual(result["action"], "PROTECTED")
        self.assertEqual(result["protection"]["stop"], 10)
    def test_raised_stop_forces_target_replacement(self):
        j = self.ratchet_job(); target = add_order(j, position(j))
        j["management"]["bars_since_fill"] = [{"end": NOW, "close": 12.2}]
        j["quote"].update(bid=12, ask=12.2)
        self.assertEqual(position(j)["action"], "CANCEL")
        target["state"] = "CANCELLED"
        result = position(j)
        self.assertEqual(result["action"], "SELL_LIMIT")
        self.assertEqual(read_tag(result["fields"]["text"])["s"], 11.6)
    def test_native_stop_suppresses_the_software_exit(self):
        j, target = protected()
        j["orders"].append({"order_id": "stop-1", "state": "WORKING", "quantity": 2, "filled_quantity": 0,
                            "side": "SELL", "type": "STOP", "symbol": j["symbol"], "price": 6.5})
        j["quote"].update(bid=6.4, ask=6.6)
        result = position(j)
        self.assertEqual(result["action"], "HOLD")
        self.assertEqual(result["native_stop"]["order_id"], "stop-1")
    def test_software_exit_survives_after_native_stop_disappears(self):
        j, target = protected(); j["quote"].update(bid=6.4, ask=6.6)
        self.assertEqual(position(j)["action"], "CANCEL")
    def test_duplicate_native_stops_are_refused(self):
        j, target = protected()
        for oid in ("stop-1", "stop-2"):
            j["orders"].append({"order_id": oid, "state": "WORKING", "quantity": 2, "filled_quantity": 0,
                                "side": "SELL", "type": "STOP", "symbol": j["symbol"], "price": 6.5})
        with self.assertRaises(RiskError): position(j)


class StopPlan(unittest.TestCase):
    def plan_job(self):
        j = protected()[0]
        j.update(desired_stop=6.5, tick_size=0.01)
        return j
    def test_place_then_ok_then_replace(self):
        j = self.plan_job()
        self.assertEqual(stop_plan(j)["action"], "STOP")
        j["orders"].append({"order_id": "stop-1", "state": "WORKING", "quantity": 2, "filled_quantity": 0,
                            "side": "SELL", "type": "STOP", "symbol": j["symbol"], "price": 6.5})
        self.assertEqual(stop_plan(j)["action"], "OK")
        j["desired_stop"] = 8
        replace = stop_plan(j)
        self.assertEqual(replace["action"], "CANCEL")
        self.assertEqual(replace["fields"]["order_ids"], ["stop-1"])
        self.assertEqual(replace["next_fields"]["price"], 8)
        j["orders"][-1]["state"] = "PENDING_CANCEL"
        self.assertEqual(stop_plan(j)["action"], "RECONCILE")
    def test_no_stop_without_a_position(self):
        j = self.plan_job(); j["position_quantity"] = 0
        j["orders"].append({"order_id": "stop-1", "state": "WORKING", "quantity": 2, "filled_quantity": 0,
                            "side": "SELL", "type": "STOP", "symbol": j["symbol"], "price": 6.5})
        self.assertEqual(stop_plan(j)["order_ids"], ["stop-1"])
    def test_suppressed_when_orders_are_disabled(self):
        j = self.plan_job(); j["no_orders"] = True
        self.assertEqual(stop_plan(j)["action"], "SUPPRESSED")


class FlattenPath(unittest.TestCase):
    def test_option_bid_retry_market_with_confirmed_cancels(self):
        j, target = protected(); j["flatten"] = True
        self.assertEqual(position(j)["action"], "CANCEL")
        target["state"] = "CANCELLED"
        first = position(j); self.assertEqual(first["action"], "SELL_LIMIT")
        order = add_order(j, first, "exit-1")
        self.assertEqual(position(j)["action"], "CANCEL")
        order["state"] = "CANCELLED"
        second = position(j); self.assertEqual(second["action"], "SELL_LIMIT")
        order = add_order(j, second, "exit-2"); order["state"] = "CANCELLED"
        self.assertEqual(position(j)["action"], "SELL_MARKET")
    def test_flatten_ignores_missing_management_and_state(self):
        j = held_job(); j.update(flatten=True, instrument="STOCK"); j.pop("state"); j.pop("management")
        self.assertEqual(position(j)["action"], "SELL_MARKET")
    def test_management_continues_after_entry_cutoff(self):
        self.assertEqual(mode("2026-11-20T20:00:00Z"), "MANAGE")
        self.assertEqual(mode("2026-11-20T20:30:00Z"), "MANAGE")
        self.assertEqual(mode("2026-11-20T20:45:00Z"), "FLATTEN")
    def test_half_day(self):
        self.assertEqual(mode("2026-11-27T17:00:00Z"), "MANAGE")
        self.assertEqual(mode("2026-11-27T17:45:00Z"), "FLATTEN")
    def test_holiday(self):
        self.assertEqual(mode("2026-11-26T17:45:00Z"), "CLOSED")
    def test_tag_length_is_enforced(self):
        with self.assertRaises(RiskError): text_tag({"x": "a" * 100})


if __name__ == "__main__":
    unittest.main(verbosity=2)
