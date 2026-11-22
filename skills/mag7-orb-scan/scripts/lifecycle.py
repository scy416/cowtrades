import argparse
import hashlib
import json
import re
import sys
from decimal import Decimal

from phase1 import tick_price, window
from risk import RiskError, boolean, count, fresh_quote, manage, number, size, timestamp, unique_object
from scan import to_et

ACCOUNT = 5829927
ACCOUNT_NAME = "Moomoo x Qoder AI Paper Trading Agent Challenge"
ACTIVE = {"WORKING", "PARTIAL", "PENDING_CANCEL"}
TERMINAL = {"FILLED", "CANCELLED", "REJECTED", "EXPIRED"}


def mode(now):
    local = to_et(timestamp(now))
    day = local.date().isoformat()
    if local.weekday() >= 5 or day == "2026-11-26":
        return "CLOSED"
    minute = local.hour * 60 + local.minute
    if minute < 4 * 60 or minute >= 20 * 60:
        return "CLOSED"
    if day == "2026-11-27" or day == "2026-11-25" or local.weekday() == 4:
        if minute >= (12 * 60 + 45 if day == "2026-11-27" else 15 * 60 + 45):
            return "FLATTEN"
    elif 15 * 60 + 45 <= minute < 16 * 60:
        return "OVERNIGHT"
    if minute < 9 * 60 + 30:
        return "PREMARKET"
    if minute >= 16 * 60:
        return "EXTENDED"
    if window(now):
        return "ENTRY"
    return "MANAGE"


def regular_session(now):
    local = to_et(timestamp(now))
    if local.weekday() >= 5 or local.date().isoformat() == "2026-11-26":
        return False
    close = 13 if local.date().isoformat() == "2026-11-27" else 16
    return 570 <= local.hour * 60 + local.minute < close * 60


def identity(job):
    account = job.get("account", {})
    if str(account.get("account_id")) != str(ACCOUNT) or account.get("account_title") != ACCOUNT_NAME or account.get("market_id") != 100:
        raise RiskError("competition account identity mismatch")
    return {"acc_id": ACCOUNT, "market": 100}


def text_tag(data):
    text = "P1:" + json.dumps(data, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    if len(text.encode("utf-8")) > 100:
        raise RiskError("order text exceeds 100 bytes")
    return text


def read_tag(text):
    if not isinstance(text, str) or not text.startswith("P1:"):
        return None
    try:
        value = json.loads(text[3:], object_pairs_hook=unique_object)
    except (ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def order_key(order_id):
    if not isinstance(order_id, str) or not order_id:
        raise RiskError("entry order identity unavailable")
    return hashlib.sha256(order_id.encode()).hexdigest()[:16]


def orders(job):
    if not boolean(job.get("orders_complete"), "orders_complete"):
        raise RiskError("complete broker order reconciliation unavailable")
    values = job.get("orders")
    if not isinstance(values, list):
        raise RiskError("orders unavailable")
    ids = set()
    for order in values:
        oid = order.get("order_id")
        if not isinstance(oid, str) or not oid or oid in ids:
            raise RiskError("invalid or duplicate order identity")
        ids.add(oid)
        if order.get("state") not in ACTIVE | TERMINAL:
            raise RiskError("unmapped broker order status")
        total = count(order.get("quantity"), "order quantity")
        filled = count(order.get("filled_quantity"), "filled quantity")
        if filled > total or (order["state"] == "FILLED" and filled != total):
            raise RiskError("contradictory order fill quantities")
    return values


def command(job, action, fields, **extra):
    result = {"action": action, "account": identity(job), **extra}
    if boolean(job.get("no_orders"), "no_orders"):
        return {**result, "action": "SUPPRESSED", "suppressed_action": action, "fields": fields}
    return {**result, "fields": fields}


def cancel(job, active, reason):
    pending = [o for o in active if o["state"] == "PENDING_CANCEL"]
    if pending:
        return {"action": "RECONCILE", "reason": "wait for terminal cancellation", "order_ids": [o["order_id"] for o in pending]}
    return command(job, "CANCEL", {"order_ids": [o["order_id"] for o in active]}, reason=reason)


def native_stop(active, side):
    want = "SELL" if side == "LONG" else "BUY"
    found = [o for o in active if o.get("type") in ("STOP", "STOP_LIMIT") and o.get("side") == want]
    if len(found) > 1:
        raise RiskError("duplicate native stops on one position")
    return None if not found else {"order_id": found[0]["order_id"], "price": found[0].get("price"),
                                   "quantity": found[0]["quantity"] - found[0]["filled_quantity"]}


def stop_plan(job):
    """Native stop maintenance: one stop per position, replaced only after its cancel is confirmed."""
    identity(job)
    observed = orders(job)
    symbol = job["symbol"]
    side = job.get("position_side")
    if side not in ("LONG", "SHORT"):
        raise RiskError("live position side unavailable")
    quantity = count(job.get("position_quantity"), "live position quantity")
    active = [o for o in observed if o.get("symbol") == symbol and o["state"] in ACTIVE]
    current = native_stop(active, side)
    if boolean(job.get("flatten", False), "flatten") or quantity == 0:
        if current:
            return {"action": "CANCEL", "order_ids": [current["order_id"]], "reason": "no stop without a live position"}
        return {"action": "NONE", "reason": "no position and no native stop"}
    desired = number(job.get("desired_stop"), "desired_stop", 0.000001)
    price = tick_price(desired, job["tick_size"], side == "SHORT")
    key = order_key(job["fill"]["order_id"])
    text = text_tag({"p": key, "z": "S"})
    if current is None:
        if any(o.get("side") == ("SELL" if side == "LONG" else "BUY") and o["state"] == "PENDING_CANCEL" for o in active):
            return {"action": "RECONCILE", "reason": "wait for terminal cancellation before placing the stop"}
        return command(job, "STOP", {"symbol": symbol, "side": "SELL" if side == "LONG" else "BUY",
                                     "order_type": "STOP", "quantity": quantity, "price": price, "text": text},
                       reason="place the native broker stop")
    if current["quantity"] == quantity and current.get("price") == price:
        return {"action": "OK", "order_id": current["order_id"], "price": price}
    if any(o["state"] == "PENDING_CANCEL" for o in active):
        return {"action": "RECONCILE", "reason": "wait for terminal cancellation before replacing the stop"}
    return command(job, "CANCEL", {"order_ids": [current["order_id"]]},
                   reason="cancel the live stop before replacing it", next_fields={
                       "symbol": symbol, "side": "SELL" if side == "LONG" else "BUY", "order_type": "STOP",
                       "quantity": quantity, "price": price, "text": text})


def entry(job):
    identity(job)
    if mode(job["now_utc"]) != "ENTRY":
        return {"action": "HOLD", "reason": "outside entry window"}
    if not boolean(job.get("audit_valid"), "audit_valid") or not boolean(job.get("management_complete"), "management_complete"):
        return {"action": "HOLD", "reason": "management and independent raw-input audit must pass first"}
    if boolean(job.get("submit_unknown", False), "submit_unknown"):
        return {"action": "RECONCILE", "reason": "uncertain submission; no retry"}
    observed = orders(job)
    symbol = job["symbol"]
    ticker = job["sizing"]["ticker"]
    instrument = job["sizing"]["instrument"]
    pattern = r"US\." + re.escape(ticker) + (r"\d{6}C\d+" if instrument == "CALL" else "")
    if not re.fullmatch(pattern, symbol):
        raise RiskError("entry symbol/instrument mismatch")
    if any(o["state"] in ACTIVE and o.get("underlying") == ticker for o in observed):
        return {"action": "HOLD", "reason": "pending order for underlying"}
    sizing = dict(job["sizing"], now_utc=job["now_utc"])
    result = size(sizing)
    cap = 10 ** 9 if instrument == "SHORT" else count(job.get("max_cash_buy_quantity"), "broker cash-only quantity")
    quantity = min(result["quantity"], cap)
    if quantity < 1:
        return {"action": "HOLD", "reason": result.get("reason", "risk or broker quantity cap"), "sizing": result}
    bid, ask = fresh_quote(job["quote"], job["now_utc"])
    limit = number(sizing["entry"], "entry", 0.000001)
    tick = number(job["tick_size"], "tick_size", 0.000001)
    if not Decimal(str(limit)) % Decimal(str(tick)) == 0:
        raise RiskError("entry price is not tick aligned")
    if limit > ask * 1.0005 + tick:
        raise RiskError("entry moved beyond checked quote")
    if instrument == "SHORT" and limit < bid * 0.9995 - tick:
        raise RiskError("entry moved beyond checked quote")
    key = hashlib.sha256((job["cycle_id"] + symbol).encode()).hexdigest()[:16]
    tag = {"e": key, "f": "T" if sizing["setup_family"] == "TREND" else "S"}
    if instrument in ("STOCK", "SHORT"):
        tag["s"] = number(sizing["initial_stop"], "initial_stop", 0.000001)
    else:
        tag["g"] = number(job["base_target_gain"], "base_target_gain", 0.2)
    text = text_tag(tag)
    if any(o.get("text") == text for o in observed):
        return {"action": "HOLD", "reason": "entry intent already submitted"}
    return command(job, "SELL_LIMIT" if instrument == "SHORT" else "BUY_LIMIT",
                   {"symbol": symbol, "quantity": quantity, "price": limit, "text": text}, sizing=result)


def position(job):
    identity(job)
    observed = orders(job)
    symbol = job["symbol"]
    active = [o for o in observed if o.get("symbol") == symbol and o["state"] in ACTIVE]
    quantity = count(job.get("position_quantity"), "live position quantity")
    side = job.get("position_side")
    if side not in ("LONG", "SHORT"):
        raise RiskError("live position side unavailable")
    if boolean(job.get("submit_unknown", False), "submit_unknown"):
        return {"action": "RECONCILE", "reason": "uncertain submission; no retry"}
    entry_side, exit_side = ("SELL", "BUY") if side == "SHORT" else ("BUY", "SELL")
    if quantity == 0:
        return cancel(job, active, "flat position; cancel remaining orders") if active else {"action": "FLAT"}
    pending_entries = [o for o in active if o.get("side") == entry_side]
    if pending_entries:
        return cancel(job, pending_entries, "cancel entry remainder before protecting confirmed fill")
    if any(o.get("side") != exit_side for o in active):
        raise RiskError("unknown active order side")
    native = native_stop(active, side)
    flatten = boolean(job.get("flatten", False), "flatten") or mode(job["now_utc"]) == "FLATTEN"
    try:
        fill = job["fill"]
        key = order_key(fill["order_id"])
        matching = [o for o in observed if o["order_id"] == fill["order_id"] and o.get("symbol") == symbol and o.get("side") == entry_side]
        if len(matching) != 1 or matching[0]["filled_quantity"] < quantity:
            raise RiskError("entry fill does not cover live position")
        if fill.get("time_source") not in ("broker_fill", "broker_order_update"):
            raise RiskError("actual broker fill timestamp unavailable")
        entry_tag = read_tag(matching[0].get("text")) or {}
        state = {}
        family = "TREND" if entry_tag.get("f") == "T" else "SCALP"
        tags = [read_tag(o.get("text")) for o in observed]
        tags = [t for t in tags if t and t.get("p") == key and "h" in t]
        if tags:
            haircut = number(tags[0]["h"], "fill_half_spread", 0)
            if any(number(t["h"], "fill_half_spread", 0) != haircut for t in tags):
                raise RiskError("conflicting fixed fill haircuts")
            haircut_source = "resting take-profit remark"
        elif boolean(job.get("first_fill_observation", False), "first_fill_observation"):
            bid, ask = fresh_quote(job["fill_quote"], job["now_utc"])
            if abs((timestamp(job["fill_quote"]["ts"]) - timestamp(fill["time"])).total_seconds()) > 120:
                raise RiskError("quote does not bracket first fill observation")
            haircut = float((Decimal(str(ask)) - Decimal(str(bid))) / 2)
            haircut_source = "first fill quote"
        else:
            bid, ask = fresh_quote(job["quote"], job["now_utc"])
            haircut = float((Decimal(str(ask)) - Decimal(str(bid))) / 2)
            haircut_source = "current spread approximation"
        data = dict(job["management"], now_utc=job["now_utc"], fill_time=fill["time"], fill_price=fill["price"],
                    instrument="SHORT" if side == "SHORT" else job["instrument"], quote=job["quote"], setup_family=family,
                    setup_stop=entry_tag.get("s"), base_target_gain=entry_tag.get("g"),
                    fill_half_spread=haircut)
        decision = manage(data)
        protection = {"position_key": key, "fill_price": fill["price"], "fill_time": fill["time"],
                      "fill_half_spread": haircut, "haircut_source": haircut_source, **decision}
    except (RiskError, ValueError, KeyError, TypeError):
        decision = {"action": "EXIT", "reason": "protection inputs unavailable or inconsistent"}
        state = job.get("state")
        protection = decision
    if (not flatten and native and decision["action"] == "EXIT"
            and decision.get("reason") == "software stop breached"):
        return {"action": "HOLD", "reason": "software stop breached; native stop is working",
                "native_stop": native, "protection": protection, "state": state}
    if flatten or decision["action"] == "EXIT":
        if active:
            return {**cancel(job, active, "cancel and confirm before exit"), "protection": protection, "state": state}
        if job["instrument"] in ("CALL", "PUT") and (flatten or "stop" in decision):
            flatten_key = hashlib.sha256((symbol + to_et(timestamp(job["now_utc"])).date().isoformat()).encode()).hexdigest()[:16]
            exit_tags = [read_tag(o.get("text")) for o in observed if o.get("symbol") == symbol and o["state"] in TERMINAL]
            attempts = max([0] + [count(t.get("n"), "flatten attempt") for t in exit_tags if t and t.get("x") == flatten_key])
            if attempts < 2:
                bid, ask = fresh_quote(job["quote"], job["now_utc"])
                price = tick_price(bid, job["tick_size"], False)
                return command(job, "SELL_LIMIT", {"symbol": symbol, "quantity": quantity, "price": price,
                               "text": text_tag({"x": flatten_key, "n": attempts + 1})},
                               reason="exit bid limit; confirm/cancel before retry", protection=protection, state=state)
        return command(job, exit_side + "_MARKET", {"symbol": symbol, "quantity": quantity}, protection=protection, state=state)
    target = tick_price(decision["target"], job["tick_size"], side != "SHORT")
    resting = [o for o in active if native is None or o["order_id"] != native["order_id"]]
    correct = [o for o in resting if o.get("side") == exit_side and o.get("type") == "LIMIT"
               and o["quantity"] - o["filled_quantity"] == quantity and o.get("price") == target]
    enforced = float(Decimal(str(decision["highest_enforced_stop"])).quantize(Decimal("0.0001")))
    tag = text_tag({"p": key, "h": haircut, "s": enforced})
    if len(resting) == 1 and len(correct) == 1 and correct[0].get("text") == tag:
        return {"action": "PROTECTED", "take_profit_order_id": correct[0]["order_id"],
                "take_profit_price": correct[0]["price"], "native_stop": native, "protection": protection}
    if resting:
        return {**cancel(job, resting, "replace target only after terminal cancellation"), "state": state,
                "native_stop": native, "protection": protection}
    return command(job, exit_side + "_LIMIT", {"symbol": symbol, "quantity": quantity, "price": target, "text": tag},
                   reason="establish one resting take-profit", state=state,
                   native_stop=native, protection=protection)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("entry", "position", "stop", "mode"))
    parser.add_argument("--input", required=True)
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    try:
        with open(args.input, encoding="utf-8") as stream:
            job = json.load(stream, object_pairs_hook=unique_object)
        result = {"mode": mode(job["now_utc"])} if args.operation == "mode" else {"entry": entry, "position": position, "stop": stop_plan}[args.operation](job)
        text = json.dumps(result, allow_nan=False, separators=(",", ":"))
        if args.output:
            with open(args.output, "w", encoding="utf-8") as stream:
                stream.write(text + "\n")
        print(text)
        return 0
    except (RiskError, ValueError, KeyError, TypeError, OSError) as error:
        print(json.dumps({"action": "ERROR", "reason": str(error), "quiet": False, "entries_allowed": False}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
