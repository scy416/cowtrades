import json
import re
from decimal import Decimal, InvalidOperation

from lifecycle import ACCOUNT, identity
from phase1 import candles
from risk import RiskError, count, number, timestamp, unique_object
from scan import MAG7, to_et
from runtime import BrokerError


def payload(value):
    if isinstance(value, list):
        if any(not isinstance(b, dict) or b.get("type") != "text" for b in value):
            raise BrokerError("unsupported MCP result content", "REQUEST")
        value = "".join(b.get("text", "") for b in value)
    if isinstance(value, str):
        try:
            value = json.loads(value, object_pairs_hook=unique_object)
        except (ValueError, TypeError) as error:
            raise BrokerError("MCP result is truncated or invalid JSON", "REQUEST") from error
    if not isinstance(value, dict) or type(value.get("ret_code")) is not int:
        raise BrokerError("broker result envelope unavailable", "REQUEST")
    if value["ret_code"] != 0:
        raise BrokerError("broker code %s: %s" % (value["ret_code"], value.get("ret_msg", "")))
    if not isinstance(value.get("data"), dict):
        raise BrokerError("broker data object unavailable", "REQUEST")
    return value


def numeric(value, field, minimum=None):
    if isinstance(value, str):
        try:
            value = float(Decimal(value))
        except (InvalidOperation, ValueError, OverflowError) as error:
            raise RiskError(field + " is not a broker numeric value") from error
    return number(value, field, minimum)


def account(value):
    rows = payload(value)["data"].get("accounts")
    if not isinstance(rows, list):
        raise BrokerError("account list unavailable", "REQUEST")
    selected = [r for r in rows if isinstance(r, dict) and str(r.get("account_id")) == str(ACCOUNT)]
    if len(selected) != 1:
        raise BrokerError("competition account missing or duplicated")
    identity({"account": selected[0]})
    return selected[0]


def quotes(value):
    rows = payload(value)["data"].get("snapshot_list")
    if not isinstance(rows, list):
        raise BrokerError("snapshot list unavailable", "REQUEST")
    result = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("code"), str) or row["code"] in result:
            raise BrokerError("invalid or duplicate snapshot identity", "REQUEST")
        result[row["code"]] = {"bid": numeric(row.get("bid_price"), "bid_price", 0),
                               "ask": numeric(row.get("ask_price"), "ask_price", 0),
                               "last": numeric(row.get("last_price"), "last_price", 0),
                               "ts": timestamp(row.get("update_time")).isoformat()}
    return result


def history_bars(value, minutes, now):
    rows = payload(value)["data"].get("kline_list")
    if not isinstance(rows, list):
        raise BrokerError("kline list unavailable", "REQUEST")
    converted = []
    for row in rows:
        if not isinstance(row, dict):
            raise BrokerError("kline is not an object", "REQUEST")
        converted.append({"end": timestamp(row.get("time_key")).isoformat(),
                          **{k: numeric(row.get(k), k, 0) for k in ("open", "high", "low", "close", "volume", "turnover")}})
    checked = candles(converted, minutes, now)
    return [{**b, "end": b["end"].isoformat()} for b in checked]


def order_pages(pages):
    if not isinstance(pages, list) or not pages:
        raise BrokerError("order pagination unavailable")
    rows = []
    expected_key = None
    seen_keys = set()
    for index, page in enumerate(pages):
        if page.get("request_next_key") != expected_key:
            raise BrokerError("order page request does not match broker cursor")
        value = payload(page["result"])
        batch = value["data"].get("orders")
        pagination = value.get("pagination")
        if not isinstance(batch, list) or not isinstance(pagination, dict) or type(pagination.get("has_more")) is not bool:
            raise BrokerError("order rows or pagination missing", "REQUEST")
        rows.extend(batch)
        more = pagination["has_more"]
        if not more:
            if index != len(pages) - 1:
                raise BrokerError("unexpected pages after terminal cursor")
            return rows
        expected_key = pagination.get("next_key")
        if not isinstance(expected_key, str) or not expected_key or expected_key in seen_keys:
            raise BrokerError("invalid or repeated order cursor")
        seen_keys.add(expected_key)
    raise BrokerError("broker order history truncated; next page required")


def order_request(operation, fields, verified_account):
    identity({"account": verified_account})
    args = {"acc_id": str(ACCOUNT), "market": 100}
    if operation == "cancel":
        oid = fields.get("order_id")
        if not isinstance(oid, str) or not oid:
            raise RiskError("cancel requires an exact broker order ID")
        return {"tool": "sim_trade_cancel_order", "arguments": {**args, "order_id": oid}}
    if operation != "submit":
        raise RiskError("unsupported broker mutation")
    symbol = fields.get("symbol")
    match = re.fullmatch(r"US\.([A-Z]+)(?:\d{6}[CP]\d+)?", symbol or "")
    if not match or match[1] not in MAG7:
        raise RiskError("order symbol outside Mag 7")
    side = {"BUY": 1, "SELL": 2}.get(fields.get("side"))
    kind = {"LIMIT": 1, "MARKET": 3, "STOP": 4}.get(fields.get("order_type"))
    quantity = count(fields.get("quantity"), "order quantity")
    if side is None or kind is None or quantity < 1:
        raise RiskError("order side, type or quantity invalid")
    text = fields.get("text")
    if not isinstance(text, str) or not text.startswith("P1:") or len(text.encode("utf-8")) > 100:
        raise RiskError("bounded Phase 1 order text required")
    args.update(symbol=symbol, order_side=side, order_type=kind, qty=str(quantity), text=text)
    if kind in (1, 4):
        price = number(fields.get("price"), "limit price", 0.000001)
        args["price"] = format(Decimal(str(price)), "f")
    elif fields.get("price") is not None:
        raise RiskError("market order must not carry a limit price")
    return {"tool": "sim_trade_input_order", "arguments": args}


ORDER_STATE = {1: "WORKING", 2: "WORKING", 3: "WORKING", 4: "PARTIAL", 5: "FILLED",
               6: "PENDING_CANCEL", 7: "PENDING_CANCEL", 8: "CANCELLED", 9: "CANCELLED",
               10: "REJECTED", 11: "EXPIRED", 12: "CANCELLED"}
ORDER_STATE_TEXT = {"WAITING_SUBMIT": "WORKING", "SUBMITTING": "WORKING", "SUBMITTED": "WORKING",
                    "WORKING": "WORKING", "OPEN": "WORKING", "FILLED_PART": "PARTIAL",
                    "PARTIAL": "PARTIAL", "PARTIALLY_FILLED": "PARTIAL", "FILLED_ALL": "FILLED",
                    "FILLED": "FILLED", "CANCELLING_PART": "PENDING_CANCEL",
                    "CANCELLING_ALL": "PENDING_CANCEL", "CANCELLED_PART": "CANCELLED",
                    "CANCELLED_ALL": "CANCELLED", "CANCELLED": "CANCELLED", "CANCELED": "CANCELLED",
                    "FAILED": "REJECTED", "REJECTED": "REJECTED", "DISABLED": "EXPIRED",
                    "EXPIRED": "EXPIRED", "DELETED": "CANCELLED"}
OPTION = re.compile(r"US\.([A-Z]{1,5})(\d{6})([CP])(\d{2,8})")


def multiplier(symbol):
    return 100 if OPTION.fullmatch(symbol) else 1


def split_symbol(symbol):
    if not isinstance(symbol, str):
        raise BrokerError("order or position symbol is not text", "REQUEST")
    match = OPTION.fullmatch(symbol)
    if match:
        return {"underlying": match[1], "instrument": "CALL" if match[3] == "C" else "PUT"}
    match = re.fullmatch(r"US\.([A-Z]{1,5})", symbol)
    if match and match[1] in MAG7:
        return {"underlying": match[1], "instrument": "STOCK"}
    raise BrokerError("unsupported broker symbol " + symbol, "REQUEST")


def pick(row, *names):
    found = [(name, row[name]) for name in names if row.get(name) is not None]
    if not found:
        return None
    if len({json.dumps(value) for _, value in found}) > 1:
        raise BrokerError("conflicting " + names[0] + " values", "REQUEST")
    return found[0][1]


def integer(value, field):
    try:
        return int(Decimal(str(value)))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise BrokerError(field + " is not a broker integer", "REQUEST") from error


def state_of(value):
    if type(value) is int and value in ORDER_STATE:
        return ORDER_STATE[value]
    if isinstance(value, str) and value.strip().upper() in ORDER_STATE_TEXT:
        return ORDER_STATE_TEXT[value.strip().upper()]
    raise BrokerError("unmapped broker order status %r" % (value,), "REQUEST")


def order_row(row):
    if not isinstance(row, dict):
        raise BrokerError("order row is not an object", "REQUEST")
    oid = pick(row, "order_id", "orderId")
    if not isinstance(oid, str) or not oid:
        raise BrokerError("order identity unavailable", "REQUEST")
    symbol = pick(row, "code", "symbol")
    side = {1: "BUY", 2: "SELL"}.get(pick(row, "trd_side", "side"))
    # Order-type codes for native stops are unverified until the 2026-11-23 paper test.
    kind = {1: "LIMIT", 3: "MARKET", 4: "STOP", 5: "STOP_LIMIT"}.get(pick(row, "order_type", "type"))
    if side is None or kind is None:
        raise BrokerError("order %s side or type unmapped" % oid, "REQUEST")
    quantity = integer(pick(row, "qty", "quantity"), "order quantity")
    filled = integer(pick(row, "dealt_qty", "filled_qty", "filled_quantity") or 0, "filled quantity")
    state = state_of(pick(row, "order_status", "status"))
    if quantity < 1 or not 0 <= filled <= quantity:
        raise BrokerError("order %s quantity contradicts fill" % oid, "REQUEST")
    if state == "FILLED" and filled != quantity:
        raise BrokerError("order %s marked filled with partial quantity" % oid, "REQUEST")
    if state == "PARTIAL" and not 0 < filled < quantity:
        raise BrokerError("order %s marked partial without a partial fill" % oid, "REQUEST")
    if state == "CANCELLED" and filled == quantity:
        raise BrokerError("order %s marked cancelled but fully filled" % oid, "REQUEST")
    price = pick(row, "price")
    price = None if price in (None, 0, "0", "0.0") else numeric(price, "order price", 0.000001)
    if kind in ("LIMIT", "STOP", "STOP_LIMIT") and price is None:
        raise BrokerError("order %s limit price unavailable" % oid, "REQUEST")
    average = pick(row, "dealt_avg_price", "avg_fill_price", "average_fill_price")
    fill_price = numeric(average, "fill price", 0.000001) if filled else None
    if filled and fill_price is None:
        raise BrokerError("order %s fill price unavailable" % oid, "REQUEST")
    stamp = pick(row, "update_time", "updated_time", "fill_time") if filled else None
    fill_time = timestamp(stamp).isoformat() if stamp is not None else None
    created = pick(row, "create_time", "created_at")
    text = pick(row, "text", "remark", "note")
    if text is not None and not isinstance(text, str):
        raise BrokerError("order %s text is not text" % oid, "REQUEST")
    return {"order_id": oid, "symbol": symbol, "side": side, "type": kind, "quantity": quantity,
            "filled_quantity": filled, "state": state, "price": price, "text": text,
            "fill_price": fill_price, "fill_time": fill_time,
            "created_at": timestamp(created).isoformat() if created is not None else None,
            **split_symbol(symbol)}


def position_row(row, orders, marks):
    if not isinstance(row, dict):
        raise BrokerError("position row is not an object", "REQUEST")
    symbol = pick(row, "code", "symbol")
    quantity = integer(pick(row, "qty", "quantity"), "position quantity")
    side = pick(row, "position_side", "side")
    if side is None:
        side = "SHORT" if quantity < 0 else "LONG"
    if side not in ("LONG", "SHORT"):
        raise BrokerError("position side unmapped for " + str(symbol), "REQUEST")
    quantity = abs(quantity)
    if quantity == 0:
        raise BrokerError("zero-quantity position row must be omitted", "REQUEST")
    cost = pick(row, "cost_price", "avg_cost", "average_cost")
    fill_price = numeric(cost, "position cost", 0.000001)
    mark = marks.get(symbol)
    if not isinstance(mark, dict) or mark.get("last") is None:
        raise BrokerError("position mark unavailable for " + symbol, "REQUEST")
    last = numeric(mark["last"], "position mark", 0.000001)
    unit = multiplier(symbol)
    wanted = "BUY" if side == "LONG" else "SELL"
    entries = [o for o in orders if o["symbol"] == symbol and o["side"] == wanted and o["filled_quantity"] > 0]
    if not entries:
        raise BrokerError("entry order for live position unavailable: " + symbol, "REQUEST")
    entry = max(entries, key=lambda o: (o["fill_time"] or "", o["order_id"]))
    return {"symbol": symbol, "side": side, "quantity": quantity, "fill_price": fill_price,
            **split_symbol(symbol), "market_value": quantity * last * unit,
            "cost_basis": quantity * fill_price * unit, "entry_order_id": entry["order_id"]}


def realised_from_fills(rows, positions, day):
    today = [r for r in rows if r["filled_quantity"] > 0 and r["fill_time"]
             and to_et(timestamp(r["fill_time"])).date() == day]
    total = 0.0
    book = {}
    for row in sorted(today, key=lambda r: r["fill_time"]):
        lots = book.setdefault(row["symbol"], [])
        direction = 1 if row["side"] == "BUY" else -1
        remaining = row["filled_quantity"]
        while remaining and lots and lots[0][0] != direction:
            lot = lots[0]
            take = min(remaining, lot[1])
            total += take * (row["fill_price"] - lot[2]) * lot[0] * multiplier(row["symbol"])
            lot[1] -= take
            remaining -= take
            if not lot[1]:
                lots.pop(0)
        if remaining:
            lots.append([direction, remaining, row["fill_price"]])
    opened = {r["order_id"] for r in today}
    for symbol, lots in book.items():
        if not lots:
            continue
        live = next((p for p in positions if p["symbol"] == symbol), None)
        if live is None or live["entry_order_id"] not in opened:
            return None
    return round(total, 2)


def snapshot(account_result, cash_result, position_result, pages, now, marks=None, market_clock=None):
    verified = account(account_result)
    cash = payload(cash_result)["data"]
    raw_positions = payload(position_result)["data"].get("positions")
    if not isinstance(raw_positions, list):
        raise BrokerError("position list unavailable", "REQUEST")
    rows = [order_row(row) for row in order_pages(pages)]
    positions = [position_row(row, rows, marks or {}) for row in raw_positions]
    unrealized = cash.get("unrealized_profit")
    realized = cash.get("realized_profit")
    if unrealized is None:
        unrealized = round(sum(p["cost_basis"] - p["market_value"] if p["side"] == "SHORT"
                               else p["market_value"] - p["cost_basis"] for p in positions), 2)
    else:
        unrealized = numeric(unrealized, "unrealized_profit")
    if realized is not None:
        realized = numeric(realized, "realized_profit")
    source = "broker"
    if realized is None:
        realized = realised_from_fills(rows, positions, to_et(timestamp(now)).date())
        source = "fills fifo" if realized is not None else "unavailable"
    return {"account": verified, "now_utc": timestamp(now).isoformat(),
            "market_clock": timestamp(market_clock or now).isoformat(), "realised_source": source,
            "orders_complete": True, "positions_complete": True, "orders": rows, "positions": positions,
            "net_assets": numeric(cash.get("total_asset"), "total_asset", 0),
            "cash_available": max(0, numeric(cash.get("balance"), "balance", 0) - numeric(cash.get("hold"), "hold", 0)),
            "today_realized": None if realized is None else realized,
            "unrealized": unrealized, "kill": False}


def position_context(snap, position, bars=None):
    from lifecycle import read_tag
    entry = next((o for o in snap["orders"] if o["order_id"] == position["entry_order_id"]), None)
    if entry is None:
        raise BrokerError("entry order for live position missing from history", "REQUEST")
    fill = {"order_id": entry["order_id"], "time": entry.get("fill_time"),
            "time_source": "broker_order_update", "price": entry.get("fill_price")}
    history = isinstance(bars, list)
    tags = [read_tag(o.get("text")) for o in snap["orders"]
            if o["symbol"] == position["symbol"] and o.get("text")]
    stops = [number(t["s"], "highest_enforced_stop", 0) for t in tags if t and t.get("s") is not None]
    saved = (min if position.get("side") == "SHORT" else max)(stops) if stops else None
    return {"fill": fill, "management": {"history_complete": history, "bars_since_fill": bars or [],
            "momentum_fading": False, "strong_fresh_signal": False, "setup_invalidated": False,
            "highest_enforced_stop": saved}}
