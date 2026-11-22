import copy
import json
import re
from datetime import date
from decimal import Decimal

from lifecycle import ACTIVE, TERMINAL, entry, identity, mode, position, read_tag, regular_session, stop_plan, text_tag
from phase1 import audit, tick_price
from risk import RiskError, account_gate, count, fresh_quote, interest, number, timestamp, unique_object
from scan import MAG7, to_et


def contract_expiry(symbol):
    match = re.search(r"(\d{6})[CP]\d+$", symbol.rsplit(".", 1)[-1])
    if not match:
        raise RiskError("contract code carries no expiry")
    code = match.group(1)
    return date(2000 + int(code[:2]), int(code[2:4]), int(code[4:6]))


class BrokerError(Exception):
    def __init__(self, message, category="PLATFORM", uncertain=False):
        super().__init__(message)
        self.category = category
        self.uncertain = uncertain


class Runtime:
    def __init__(self, broker, no_orders=True, polls=3, native_stops=False):
        if type(no_orders) is not bool or type(polls) is not int or not 1 <= polls <= 5:
            raise RiskError("invalid runtime controls")
        if type(native_stops) is not bool:
            raise RiskError("invalid runtime controls")
        self.broker = broker
        self.no_orders = no_orders
        self.native_stops = native_stops
        self.polls = polls
        self.events = []
        self.uncertain = False
        self.floor_latch = False
        self.daily_latch = False
        self.clock = None
        self.skew_seconds = None
        self.priced = set()
        self.carry = 0.0

    def now(self):
        return self.clock or self.broker.now()

    def event(self, action, **fields):
        self.events.append({"action": action, **fields})

    def snapshot(self):
        snap = self.broker.snapshot()
        identity({"account": snap["account"]})
        if snap.get("orders_complete") is not True or snap.get("positions_complete") is not True:
            raise BrokerError("broker reconciliation incomplete")
        from lifecycle import orders
        orders({"orders": snap["orders"], "orders_complete": True})
        symbols = set()
        for p in snap["positions"]:
            if p["symbol"] in symbols or p["side"] not in ("LONG", "SHORT"):
                raise BrokerError("ambiguous broker position")
            symbols.add(p["symbol"])
            count(p["quantity"], "position quantity")
        timestamp(snap["now_utc"])
        if self.clock is None:
            clock = snap.get("market_clock") or snap["now_utc"]
            system = self.broker.now()
            skew = round((timestamp(clock) - timestamp(system)).total_seconds())
            self.clock = clock
            self.skew_seconds = skew
            self.event("CLOCK", market_clock=timestamp(clock).isoformat(), system_clock=timestamp(system).isoformat(),
                       skew_seconds=skew, skew_flag=abs(skew) > 120,
                       source="broker market clock" if snap.get("market_clock") else "snapshot time")
        if number(snap["net_assets"], "net_assets", 0) < 75000:
            self.floor_latch = True
        return snap

    @staticmethod
    def active(snap, symbol=None):
        return [o for o in snap["orders"] if o["state"] in ACTIVE and (symbol is None or o["symbol"] == symbol)]

    @staticmethod
    def holding(snap, symbol):
        return next((p for p in snap["positions"] if p["symbol"] == symbol and p["quantity"]), None)

    def mutate(self, operation, **fields):
        if self.uncertain:
            raise BrokerError("uncertain mutation; reconcile manually before further orders", uncertain=True)
        identity({"account": self.broker.account()})
        if operation == "submit" and not regular_session(self.now()):
            if mode(self.now()) == "CLOSED" or fields.get("order_type") != "LIMIT":
                self.event("EXPECTED", reason="market closed; submission skipped without retry")
                raise BrokerError("market closed; submission skipped without retry", "EXPECTED")
        if self.no_orders:
            self.event("SUPPRESSED", operation=operation, fields=fields)
            return None
        try:
            result = getattr(self.broker, operation)(**fields)
        except BrokerError as error:
            self.uncertain = error.uncertain
            self.event("EXPECTED" if error.category == "EXPECTED" else "ERROR",
                       category=error.category, reason=str(error), uncertain=error.uncertain)
            raise
        self.event("ORDER" if operation == "submit" else "CANCEL_REQUEST", operation=operation, **fields, result=result)
        return result

    def cancel_confirm(self, order_ids):
        for oid in order_ids:
            snap = self.snapshot()
            current = next((o for o in snap["orders"] if o["order_id"] == oid), None)
            if current is None:
                self.event("ERROR", reason="cancel target missing from complete history", order_id=oid)
                return False
            if current["state"] in TERMINAL:
                continue
            if current["state"] != "PENDING_CANCEL":
                self.mutate("cancel", order_id=oid)
                if self.no_orders:
                    return False
            confirmed = False
            for _ in range(self.polls):
                snap = self.snapshot()
                current = next((o for o in snap["orders"] if o["order_id"] == oid), None)
                if current is not None and current["state"] in TERMINAL:
                    self.event("CANCEL_CONFIRMED", order_id=oid, terminal_state=current["state"], filled_quantity=current["filled_quantity"])
                    confirmed = True
                    break
            if not confirmed:
                self.event("ERROR", reason="cancellation not terminal; no independent exit allowed", order_id=oid)
                return False
        return True

    def poll_order(self, oid):
        if not isinstance(oid, str) or not oid:
            self.uncertain = True
            raise BrokerError("submission has no order identity; never retry blindly", uncertain=True)
        latest = None
        for _ in range(self.polls):
            snap = self.snapshot()
            latest = next((o for o in snap["orders"] if o["order_id"] == oid), None)
            if latest and (latest["state"] in TERMINAL or latest["filled_quantity"] > 0):
                return latest, snap
        if latest is None:
            self.uncertain = True
            raise BrokerError("submitted order absent from broker history", uncertain=True)
        return latest, snap

    def exit_position(self, symbol, emergency=False):
        snap = self.snapshot()
        if not self.cancel_confirm([o["order_id"] for o in self.active(snap, symbol)]):
            return False
        regular = regular_session(self.now())
        for attempt in range(3):
            snap = self.snapshot()
            p = self.holding(snap, symbol)
            if p is None:
                self.event("FLAT", symbol=symbol)
                return True
            if self.active(snap, symbol):
                self.event("ERROR", symbol=symbol, reason="new working order appeared during exit")
                return False
            option = p["instrument"] in ("CALL", "PUT")
            order_type = "LIMIT" if not regular or (option and not emergency and attempt < 2) else "MARKET"
            price = None
            if order_type == "LIMIT":
                quote = self.broker.quote(symbol)
                bid, ask = fresh_quote(quote, self.now())
                tick = self.broker.tick_size(symbol)
                if regular:
                    price = tick_price(bid, tick, False) if p["side"] == "LONG" else tick_price(ask, tick, True)
                else:
                    if symbol in self.priced:
                        self.event("EXPECTED", symbol=symbol, reason="one extended-hours re-price per cycle already used")
                        return False
                    self.priced.add(symbol)
                    if option:
                        price = tick_price(bid, tick, False) if p["side"] == "LONG" else tick_price(ask, tick, True)
                    else:
                        price = tick_price(bid * 0.99, tick, False) if p["side"] == "LONG" else tick_price(ask * 1.01, tick, True)
            fields = {"symbol": symbol, "side": "SELL" if p["side"] == "LONG" else "BUY",
                      "order_type": order_type, "quantity": p["quantity"], "price": price,
                      "text": text_tag({"x": symbol, "n": attempt + 1})}
            oid = self.mutate("submit", **fields)
            if self.no_orders:
                return False
            order, snap = self.poll_order(oid)
            if order["state"] in ACTIVE and not self.cancel_confirm([oid]):
                return False
            if self.holding(self.snapshot(), symbol) is None:
                self.event("EXIT", symbol=symbol, order_id=oid, order_type=order_type)
                return True
            if order_type == "MARKET":
                self.event("ERROR", symbol=symbol, reason="market exit incomplete; position remains open", order_id=oid)
                return False
        return False

    def position_job(self, snap, p, first_fill=None):
        context = self.broker.position_context(snap, p)
        job = {**context, "account": snap["account"], "orders": snap["orders"], "orders_complete": True,
               "now_utc": self.now(), "symbol": p["symbol"], "instrument": p["instrument"],
               "position_side": p["side"], "position_quantity": p["quantity"], "no_orders": False,
               "tick_size": self.broker.tick_size(p["symbol"]), "quote": self.broker.quote(p["symbol"])}
        if first_fill:
            job.update(first_fill_observation=True, fill_quote=first_fill)
        return job

    def protect(self, symbol, first_fill=None):
        for _ in range(4):
            snap = self.snapshot()
            p = self.holding(snap, symbol)
            if not p:
                return True
            if self.floor_latch or mode(self.now()) == "FLATTEN" or p["instrument"] == "PUT":
                return self.exit_position(symbol)
            try:
                plan = position(self.position_job(snap, p, first_fill))
            except (RiskError, KeyError, ValueError, BrokerError) as error:
                if isinstance(error, BrokerError) and error.category == "EXPECTED":
                    self.event("EXPECTED", symbol=symbol, reason=str(error))
                    return False
                self.event("UNPROTECTED", symbol=symbol, reason=str(error))
                return self.exit_position(symbol, emergency=True)
            protection = plan.get("protection", {})
            if plan["action"] == "PROTECTED":
                self.event("FIRST_FILL_PROTECTED" if first_fill else "MANAGED", symbol=symbol,
                           take_profit_order_id=plan["take_profit_order_id"], take_profit_price=plan["take_profit_price"],
                           management_action=protection.get("action"),
                           **{key: value for key, value in protection.items() if key != "action"})
                if not self.maintain_stop(symbol, protection):
                    self.event("STOP_ERROR", symbol=symbol, reason="native stop not confirmed; software stop is the backup")
                return True
            if plan["action"] == "RECONCILE":
                self.event("ERROR", symbol=symbol, reason=plan["reason"])
                return False
            if plan["action"] == "HOLD" and "native stop is working" in str(protection.get("reason")):
                self.event("STOP_WORKING", symbol=symbol, native_stop=plan.get("native_stop"))
                return True
            if protection.get("action") == "EXIT" or plan["action"] in ("SELL_MARKET", "BUY_MARKET"):
                return self.exit_position(symbol, emergency="stop" not in protection)
            if plan["action"] == "CANCEL":
                if not self.cancel_confirm(plan["fields"]["order_ids"]):
                    return False
                continue
            if plan["action"] in ("SELL_LIMIT", "BUY_LIMIT"):
                f = plan["fields"]
                exit_side = "SELL" if p["side"] == "LONG" else "BUY"
                try:
                    oid = self.mutate("submit", symbol=symbol, side=exit_side, order_type="LIMIT",
                                      quantity=f["quantity"], price=f["price"], text=f["text"])
                    if self.no_orders:
                        return False
                    order, after = self.poll_order(oid)
                except BrokerError as error:
                    if error.uncertain or error.category == "EXPECTED":
                        return False
                    return self.exit_position(symbol, emergency=True)
                if not self.holding(after, symbol):
                    self.event("EXIT", symbol=symbol, order_id=oid, reason="target filled immediately")
                    return True
                if order["state"] not in ACTIVE:
                    return self.exit_position(symbol, emergency=True)
                continue
            self.event("ERROR", symbol=symbol, reason="unexpected lifecycle action", plan=plan)
            return False
        self.event("UNPROTECTED", symbol=symbol, reason="protection could not be confirmed")
        return self.exit_position(symbol, emergency=True)

    def maintain_stop(self, symbol, protection):
        if not self.native_stops or self.no_orders or not regular_session(self.now()):
            return True
        desired = protection.get("stop")
        if desired is None or protection.get("action") not in ("HOLD", None):
            return True
        snap = self.snapshot()
        p = self.holding(snap, symbol)
        if p is None:
            return True
        job = {"account": snap["account"], "orders": snap["orders"], "orders_complete": True,
               "now_utc": self.now(), "symbol": symbol, "position_side": p["side"],
               "position_quantity": p["quantity"], "no_orders": False, "flatten": False,
               "tick_size": self.broker.tick_size(symbol), "desired_stop": desired,
               "fill": {"order_id": p["entry_order_id"]}}
        step = stop_plan(job)
        if step["action"] == "OK":
            return True
        if step["action"] == "RECONCILE":
            self.event("ERROR", symbol=symbol, reason=step["reason"])
            return True
        if step["action"] == "CANCEL":
            if not self.cancel_confirm(step["fields"]["order_ids"]):
                return False
            job["orders"] = self.snapshot()["orders"]
            job["now_utc"] = self.now()
            step = stop_plan(job)
        if step["action"] != "STOP":
            self.event("ERROR", symbol=symbol, reason="unexpected native stop plan", plan=step)
            return False
        fields = step["fields"]
        oid = self.mutate("submit", **fields)
        if self.no_orders:
            return False
        order, _ = self.poll_order(oid)
        if order["state"] not in ACTIVE:
            self.event("ERROR", symbol=symbol, reason="native stop not working", order_id=oid, state=order["state"])
            return False
        self.event("STOP_SET", symbol=symbol, order_id=oid, price=fields["price"], reason=step.get("reason"))
        return True

    def hold_overnight(self, symbol, snap):
        p = self.holding(snap, symbol)
        if p is None:
            return True
        if p["side"] != "LONG":
            self.event("OVERNIGHT", symbol=symbol, reason="short is never held overnight")
            return self.exit_position(symbol)
        if p["instrument"] == "PUT":
            self.event("OVERNIGHT", symbol=symbol, reason="put is never held overnight")
            return self.exit_position(symbol)
        if p["instrument"] == "CALL":
            days = (contract_expiry(symbol) - timestamp(self.now()).date()).days
            if days < 5:
                self.event("OVERNIGHT", symbol=symbol, reason=f"call expires in {days} days, under the 5-day minimum")
                return self.exit_position(symbol)
        original = next((o["quantity"] for o in snap["orders"] if o["order_id"] == p.get("entry_order_id")), None)
        if original is None:
            self.event("OVERNIGHT", symbol=symbol, reason="original entry quantity unavailable")
            return self.exit_position(symbol)
        try:
            bid, _ = fresh_quote(self.broker.quote(symbol), self.now())
            plan = position(self.position_job(snap, p))
        except (RiskError, KeyError, ValueError, BrokerError) as error:
            self.event("OVERNIGHT", symbol=symbol, reason=f"protection unavailable ({error})")
            return self.exit_position(symbol)
        protection = plan.get("protection") or {}
        keep = (protection.get("action") == "HOLD" and protection.get("stop") is not None
                and number(protection["stop"], "stop", 0) >= p["fill_price"] and bid > p["fill_price"])
        keep_quantity = max(1, original // 2)
        trim = max(0, p["quantity"] - min(p["quantity"], keep_quantity))
        if not keep:
            self.event("OVERNIGHT", symbol=symbol, reason="not in profit at breakeven or better")
            return self.exit_position(symbol)
        if trim:
            active = [o["order_id"] for o in self.active(self.snapshot(), symbol)]
            if active and not self.cancel_confirm(active):
                return False
            tick = self.broker.tick_size(symbol)
            price = tick_price(bid, tick, False)
            oid = self.mutate("submit", symbol=symbol, side="SELL", order_type="LIMIT", quantity=trim,
                              price=price, text=text_tag({"o": symbol[:14]}))
            if self.no_orders:
                return False
            order, after = self.poll_order(oid)
            if order["state"] in ACTIVE and not self.cancel_confirm([oid]):
                return False
            snap = self.snapshot()
            if self.holding(snap, symbol) is None:
                self.event("EXIT", symbol=symbol, order_id=oid, reason="overnight trim closed the position")
                return True
            self.event("OVERNIGHT_TRIM", symbol=symbol, order_id=oid, trimmed=trim)
        ok = self.protect(symbol)
        self.event("OVERNIGHT_HOLD", symbol=symbol, quantity=self.holding(self.snapshot(), symbol)["quantity"]
                   if self.holding(self.snapshot(), symbol) else 0,
                   stop=protection.get("stop"), target=protection.get("target"), success=ok)
        return ok

    def management(self, flatten=False):
        snap = self.snapshot()
        phase = mode(self.now())
        if phase == "CLOSED":
            flat = not snap["positions"] and not self.active(snap)
            self.event("EXPECTED", reason="market closed; preserve resting protection, no mutation or retry")
            self.event("MANAGEMENT_COMPLETE", success=flat, positions=len(snap["positions"]), flatten=flatten)
            return flat
        self.priced = set()
        self.carry = 0.0
        flatten = flatten or self.floor_latch or phase == "FLATTEN"
        if flatten and not self.cancel_confirm([o["order_id"] for o in self.active(snap)]):
            return False
        success = True
        if not flatten:
            shorts = {p["symbol"] for p in snap["positions"] if p["quantity"] and p["side"] == "SHORT"}
            buys = [o["order_id"] for o in self.active(snap) if o["side"] == "BUY" and o["symbol"] not in shorts]
            try:
                success = self.cancel_confirm(buys)
            except BrokerError as error:
                self.event("EXPECTED" if error.category == "EXPECTED" else "ERROR",
                           category=error.category, reason=str(error), operation="cancel")
                success = False
        for p in list(self.snapshot()["positions"]):
            if not p["quantity"]:
                continue
            try:
                if flatten:
                    ok = self.exit_position(p["symbol"])
                elif phase == "OVERNIGHT":
                    ok = self.hold_overnight(p["symbol"], self.snapshot())
                else:
                    ok = self.protect(p["symbol"])
            except (BrokerError, RiskError, KeyError, ValueError) as error:
                category = getattr(error, "category", "LOGIC")
                self.event("EXPECTED" if category == "EXPECTED" else "ERROR", symbol=p["symbol"], reason=str(error), category=category)
                ok = False
            success = ok and success
        snap = self.snapshot()
        orphan = [o["order_id"] for o in self.active(snap)
                  if o["side"] != "BUY" and self.holding(snap, o["symbol"]) is None]
        if orphan:
            try:
                success = self.cancel_confirm(orphan) and success
            except BrokerError as error:
                self.event("EXPECTED" if error.category == "EXPECTED" else "ERROR",
                           category=error.category, reason=str(error), operation="cancel")
                success = False
        self.carry, charges = interest(snap["positions"], snap["orders"], self.now())
        for row in charges:
            self.event("CARRY", **row)
        self.event("MANAGEMENT_COMPLETE", success=success, positions=len(snap["positions"]), flatten=flatten,
                   carry=self.carry)
        return success

    def gate(self, snap):
        active = self.active(snap)
        pending = {o["symbol"] for o in active if not self.holding(snap, o["symbol"])}
        realised = snap.get("today_realized")
        data = {"now_utc": snap["now_utc"], "net_assets": snap["net_assets"],
                "today_realized": None if realised is None else round(realised - self.carry, 2), "unrealized": snap.get("unrealized"),
                "orders_today": len(snap["orders"]), "position_count": len([p for p in snap["positions"] if p["quantity"]]),
                "pending_entry_count": len(pending), "kill": snap.get("kill", False)}
        gate = account_gate(data)
        self.daily_latch = self.daily_latch or "daily loss latch" in gate["reasons"]
        if self.floor_latch or self.daily_latch:
            gate["entries_allowed"] = False
        return data, gate

    def sizing(self, row, snap):
        data, gate = self.gate(snap)
        if not gate["entries_allowed"]:
            return None
        ticker = row["ticker"]
        instrument = "CALL" if row["side"] == "CALL" else "SHORT" if row["side"] == "SHORT" else "STOCK"
        option = row.get("option") or {}
        price = option["limit"] if instrument == "CALL" else row["limit_price"]
        positions = [p for p in snap["positions"] if p["quantity"]]
        active = self.active(snap)
        def exposure(p):
            return abs(number(p["market_value"], "position market value"))
        name = sum(exposure(p) for p in positions if p["underlying"] == ticker)
        premium = sum(number(p["cost_basis"], "open premium", 0) for p in positions if p["instrument"] in ("CALL", "PUT"))
        reserved_cash = 0
        for o in active:
            if o["side"] != "BUY":
                continue
            amount = (o["quantity"] - o["filled_quantity"]) * number(o["price"], "pending price", 0.000001) * (100 if o["instrument"] in ("CALL", "PUT") else 1)
            reserved_cash += amount
            if o["instrument"] in ("CALL", "PUT"):
                premium += amount
            if o["underlying"] == ticker:
                name += amount
        entry_side = "SELL" if instrument == "SHORT" else "BUY"
        entered = any(o["side"] == entry_side and o["type"] == "LIMIT" and o["filled_quantity"] > 0
                      and o["underlying"] == ticker for o in snap["orders"])
        return {**data, "ticker": ticker, "instrument": instrument, "setup_family": row["setup_family"],
                "entry": price, "initial_stop": row.get("stop_price"), "entries_today": int(entered),
                "cash_available": max(0, number(snap["cash_available"], "cash available", 0) - reserved_cash),
                "name_exposure": name, "open_pending_premium": premium,
                "qqq_weak": row["assertions"]["qqq_weak"],
                "iv_rich_or_event": option.get("iv_rich_or_event", False)}

    def enter(self, row):
        if row["side"] not in ("BUY", "CALL", "SHORT") or row["ticker"] not in MAG7:
            raise RiskError("invalid directional entry")
        snap = self.snapshot()
        sizing = self.sizing(row, snap)
        if sizing is None:
            self.event("HOLD", ticker=row["ticker"], reason="account risk gate")
            return
        symbol = row["option"]["code"] if row["side"] == "CALL" else "US." + row["ticker"]
        quote = self.broker.quote(symbol)
        job = {"account": snap["account"], "orders": snap["orders"], "orders_complete": True,
               "now_utc": self.now(), "cycle_id": row["cycle_id"], "symbol": symbol,
               "audit_valid": True, "management_complete": True, "no_orders": False,
               "quote": quote, "tick_size": self.broker.tick_size(symbol), "sizing": sizing,
               "max_cash_buy_quantity": self.broker.max_buy(symbol, sizing["entry"]),
               "base_target_gain": (row.get("option") or {}).get("base_target_gain", 0.2)}
        plan = entry(job)
        if plan["action"] not in ("BUY_LIMIT", "SELL_LIMIT"):
            self.event("HOLD", ticker=row["ticker"], plan=plan)
            return
        if sizing.get("iv_rich_or_event") and row["side"] == "CALL":
            self.event("RICH_IV", symbol=symbol, reason="rich IV → reduced call")
        f = plan["fields"]
        oid = self.mutate("submit", symbol=symbol, side="SELL" if plan["action"] == "SELL_LIMIT" else "BUY",
                          order_type="LIMIT", quantity=f["quantity"], price=f["price"], text=f["text"])
        if self.no_orders:
            return
        order, snap = self.poll_order(oid)
        fill_quote = self.broker.quote(symbol) if order["filled_quantity"] else None
        if order["state"] in ACTIVE:
            if not self.cancel_confirm([oid]):
                self.event("UNPROTECTED", symbol=symbol, reason="entry cancellation pending; cannot place overlapping orders")
                return
            snap = self.snapshot()
        if not self.holding(snap, symbol):
            self.event("UNFILLED", symbol=symbol, order_id=oid)
            return
        if fill_quote is None:
            fill_quote = self.broker.quote(symbol)
        self.event("FILL", symbol=symbol, order_id=oid)
        self.protect(symbol, first_fill=fill_quote)

    def run(self, scout=None, flatten=False):
        try:
            managed = self.management(flatten)
            snap = self.snapshot()
            if flatten or mode(self.now()) != "ENTRY":
                self.event("EXPECTED", reason="outside entry window", management_complete=managed)
                return self.result()
            if not managed or self.uncertain or self.floor_latch:
                self.event("ERROR", reason="management not reconciled; entries disabled")
                return self.result()
            if scout is None:
                return self.result()
            bundle = scout()
            checked = audit({**bundle, "now_utc": self.now(), "position_count": len(snap["positions"]), "reconciled": True})
            if checked["status"] != "VALID":
                self.event("ERROR", reason="invalid Scout output", audit=checked)
                return self.result()
            rows = [json.loads(line, object_pairs_hook=unique_object) for line in bundle["text"].splitlines() if line.strip()]
            for row in rows:
                if row["side"] != "HOLD":
                    if (timestamp(self.now()) - timestamp(row["cycle_id"])).total_seconds() > 120:
                        self.event("EXPECTED", reason="proposal expired before execution", ticker=row["ticker"])
                        continue
                    self.enter(row)
                    if self.uncertain:
                        break
        except (RiskError, ValueError, KeyError, TypeError, BrokerError) as error:
            self.event("EXPECTED" if getattr(error, "category", None) == "EXPECTED" else "ERROR",
                       category=getattr(error, "category", "LOGIC"), reason=str(error))
        return self.result()

    def result(self):
        not_quiet = any(e["action"] in ("ERROR", "UNPROTECTED", "ORDER", "FILL", "EXIT", "SUPPRESSED")
                        or (e["action"] == "MANAGEMENT_COMPLETE" and (e["positions"] > 0 or not e["success"]))
                        for e in self.events)
        return {"events": copy.deepcopy(self.events), "quiet": not not_quiet,
                "uncertain_submission": self.uncertain, "floor_latched_this_session": self.floor_latch,
                "daily_loss_latched_this_session": self.daily_latch, "no_orders": self.no_orders,
                "carry": self.carry}
