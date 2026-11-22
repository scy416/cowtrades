import copy
from decimal import Decimal

from lifecycle import ACCOUNT_NAME, ACTIVE, read_tag
from risk import timestamp
from runtime import BrokerError
from broker_data import order_request


class ReplayBroker:
    def __init__(self, now="2026-11-20T15:15:00Z"):
        self.clock = now
        self.orders = []
        self.positions = {}
        self.quotes = {}
        self.bars = {}
        self.cash = 100000.0
        self.realized = 0.0
        self.captured = []
        self.fail_target = False
        self.unknown_submit = False
        self.cancel_pending = False
        self.cancel_fill_quantity = 0
        self.entry_fill_fraction = 1
        self.exit_limit_fills = True
        self.forced_nav = None
        self.max_quantity = 10000
        self.missing_fill_time = False
        self.empty_tag = False
        self.fees = 0
        self.market_clock = None

    def now(self):
        return self.clock

    def account(self):
        return {"account_id": "5829927", "account_title": ACCOUNT_NAME, "market_id": 100}

    def quote(self, symbol):
        return copy.deepcopy(self.quotes[symbol])

    def tick_size(self, symbol):
        return 0.01

    def max_buy(self, symbol, price):
        return self.max_quantity

    def set_quote(self, symbol, bid, ask, now=None, close=None):
        if now is not None:
            self.clock = now
        self.quotes[symbol] = {"bid": bid, "ask": ask, "last": bid, "ts": self.clock}
        if close is not None:
            self.bars.setdefault(symbol, []).append({"end": self.clock, "close": close})

    def snapshot(self):
        rows = []
        value = unrealized = 0.0
        for symbol, p in self.positions.items():
            if not p["quantity"]:
                continue
            q = self.quotes[symbol]
            unit = 100 if p["instrument"] in ("CALL", "PUT") else 1
            cost = p["quantity"] * p["fill_price"] * unit
            if p["side"] == "SHORT":
                mark = q.get("last", q["bid"])
                mv = -p["quantity"] * mark * unit
                unrealized += cost + mv
            else:
                mv = p["quantity"] * q["bid"] * unit
                unrealized += mv - cost
            value += mv
            rows.append({**p, "symbol": symbol, "market_value": abs(mv), "cost_basis": cost})
        return {"account": self.account(), "now_utc": self.clock,
                "market_clock": self.market_clock or self.clock, "orders_complete": True,
                "positions_complete": True, "orders": copy.deepcopy(self.orders), "positions": rows,
                "net_assets": self.forced_nav if self.forced_nav is not None else self.cash + value,
                "cash_available": self.cash, "today_realized": self.realized, "unrealized": unrealized, "kill": False}

    def _fill(self, order, quantity, price):
        quantity = min(quantity, order["quantity"] - order["filled_quantity"])
        if not quantity:
            return
        unit = 100 if order["instrument"] in ("CALL", "PUT") else 1
        p = self.positions.get(order["symbol"])
        if order["side"] == "BUY":
            if p is not None and p["side"] == "SHORT":
                if p["quantity"] < quantity:
                    raise AssertionError("replay attempted an oversized cover")
                p["quantity"] -= quantity
                self.cash -= quantity * price * unit
                self.realized += quantity * (p["fill_price"] - price) * unit
            else:
                if p is None:
                    p = self.positions[order["symbol"]] = {"quantity": 0, "side": "LONG", "instrument": order["instrument"],
                           "underlying": order["underlying"], "fill_price": price, "entry_order_id": order["order_id"]}
                old = p["quantity"]
                p["fill_price"] = (old * p["fill_price"] + quantity * price) / (old + quantity)
                p["quantity"] += quantity
                self.cash -= quantity * price * unit
        else:
            if p is None:
                p = self.positions[order["symbol"]] = {"quantity": 0, "side": "SHORT", "instrument": order["instrument"],
                       "underlying": order["underlying"], "fill_price": price, "entry_order_id": order["order_id"]}
            if p["side"] == "LONG":
                if p["quantity"] < quantity:
                    raise AssertionError("replay attempted an oversized sell")
                p["quantity"] -= quantity
                self.cash += quantity * price * unit
                self.realized += quantity * (price - p["fill_price"]) * unit
            else:
                old = p["quantity"]
                p["fill_price"] = (old * p["fill_price"] + quantity * price) / (old + quantity)
                p["quantity"] += quantity
                self.cash += quantity * price * unit
        total = order["filled_quantity"]
        order["fill_price"] = (total * order.get("fill_price", 0) + quantity * price) / (total + quantity)
        order["filled_quantity"] += quantity
        order.setdefault("fill_time", self.clock)
        order["state"] = "FILLED" if order["filled_quantity"] == order["quantity"] else "PARTIAL"

    def submit(self, symbol, side, order_type, quantity, price, text):
        request = order_request("submit", {"symbol": symbol, "side": side, "order_type": order_type,
                                          "quantity": quantity, "price": price, "text": text}, self.account())
        self.captured.append({"operation": "submit", "symbol": symbol, "side": side, "type": order_type,
                              "quantity": quantity, "price": price, "text": text, "mcp_request": request})
        if self.unknown_submit:
            raise BrokerError("timeout after submission", uncertain=True)
        tag = read_tag(text) or {}
        if self.fail_target and "p" in tag:
            raise BrokerError("target rejected")
        instrument = "CALL" if any(c.isdigit() for c in symbol) and "C" in symbol.split(".")[-1][4:] else "STOCK"
        import re
        match = re.fullmatch(r"US\.([A-Z]+)(\d{6})([CP])(\d+)", symbol)
        if match:
            underlying = match[1]
            instrument = "CALL" if match[3] == "C" else "PUT"
        else:
            underlying = symbol.split(".")[-1]
            instrument = "STOCK"
        order = {"order_id": "replay-" + str(len(self.orders) + 1), "symbol": symbol, "side": side,
                 "type": order_type, "quantity": quantity, "filled_quantity": 0, "state": "WORKING",
                 "price": price, "text": None if self.empty_tag else text, "instrument": instrument,
                 "underlying": underlying, "created_at": self.clock, "fees": 0}
        self.orders.append(order)
        quote = self.quotes[symbol]
        covering = side == "BUY" and self.positions.get(symbol, {}).get("side") == "SHORT"
        if side == "BUY":
            if order_type != "LIMIT" and not covering:
                raise AssertionError("unexpected market entry in replay")
            if covering:
                if order_type == "MARKET" or price >= quote["ask"]:
                    self._fill(order, quantity, quote["ask"])
            else:
                self._fill(order, int(quantity * self.entry_fill_fraction), min(price, quote["ask"]))
        elif order_type == "MARKET" or (order_type == "LIMIT" and self.exit_limit_fills and price <= quote["bid"]):
            self._fill(order, quantity, quote["bid"])
        return order["order_id"]

    def cancel(self, order_id):
        self.captured.append({"operation": "cancel", "order_id": order_id,
                              "mcp_request": order_request("cancel", {"order_id": order_id}, self.account())})
        order = next(o for o in self.orders if o["order_id"] == order_id)
        if order["state"] in ACTIVE:
            if self.cancel_fill_quantity:
                self._fill(order, self.cancel_fill_quantity, self.quotes[order["symbol"]]["bid"])
                self.cancel_fill_quantity = 0
            if order["state"] != "FILLED":
                order["state"] = "PENDING_CANCEL" if self.cancel_pending else "CANCELLED"
        return {"accepted": True}

    def position_context(self, snap, p):
        order = next(o for o in snap["orders"] if o["order_id"] == p["entry_order_id"])
        fill = {"order_id": order["order_id"], "time": order.get("fill_time"), "time_source": "broker_order_update", "price": order.get("fill_price")}
        if self.missing_fill_time:
            fill["time"] = None
        tags = [read_tag(o.get("text")) for o in snap["orders"] if o["symbol"] == p["symbol"]]
        stops = [t["s"] for t in tags if t and isinstance(t.get("s"), (int, float))]
        return {"fill": fill, "management": {"history_complete": True,
                "bars_since_fill": [b for b in self.bars.get(p["symbol"], []) if not fill["time"] or timestamp(b["end"]) >= timestamp(fill["time"])],
                "momentum_fading": False, "strong_fresh_signal": False, "setup_invalidated": False,
                "highest_enforced_stop": (min if p.get("side") == "SHORT" else max)(stops) if stops else None}}
