#!/usr/bin/env python3
import argparse
import json
import math
import sys
from decimal import Decimal, ROUND_FLOOR

from scan import MAG7, ScanError, parse_ts, to_et


class RiskError(ValueError):
    pass


def number(value, field, minimum=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RiskError(field + " must be numeric")
    try:
        value = float(value)
    except OverflowError:
        raise RiskError(field + " is out of range")
    if not math.isfinite(value) or (minimum is not None and value < minimum):
        raise RiskError(field + " is out of range")
    return value


def count(value, field):
    number(value, field, 0)
    if not isinstance(value, int):
        raise RiskError(field + " must be an integer")
    return value


def boolean(value, field):
    if not isinstance(value, bool):
        raise RiskError(field + " must be boolean")
    return value


def timestamp(value):
    try:
        return parse_ts(value, "timestamp")
    except (ScanError, OverflowError) as exc:
        raise RiskError(str(exc)) from exc


def fresh_quote(quote, now):
    bid = number(quote.get("bid"), "bid", 0.000001)
    ask = number(quote.get("ask"), "ask", bid)
    age = (timestamp(now) - timestamp(quote.get("ts"))).total_seconds()
    if not 0 <= age <= 120:
        raise RiskError("quote stale or in future")
    return bid, ask


def family(value):
    return value if value in ("TREND", "SCALP") else "SCALP"


def merge_state(current, update):
    permitted = {"positions", "days", "floor_latch"}
    if set(current) - permitted or set(update) - permitted:
        raise RiskError("unapproved persistent state")
    result = {"positions": {}, "days": {}, "floor_latch": False}
    for source in (current, update):
        result["floor_latch"] |= boolean(source.get("floor_latch", False), "floor_latch")
        for key, item in source.get("positions", {}).items():
            if set(item) != {"highest_enforced_stop", "setup_family"}:
                raise RiskError("unapproved position state")
            stop = number(item["highest_enforced_stop"], "highest_enforced_stop", 0)
            setup = family(item["setup_family"])
            old = result["positions"].get(key)
            if old:
                stop = max(stop, old["highest_enforced_stop"])
                if setup != old["setup_family"]:
                    setup = "SCALP"
            result["positions"][key] = {"highest_enforced_stop": stop, "setup_family": setup}
        for day, item in source.get("days", {}).items():
            if set(item) != {"day_start_equity", "daily_loss_latch"}:
                raise RiskError("unapproved daily state")
            start = number(item["day_start_equity"], "day_start_equity", 0.000001)
            latch = boolean(item["daily_loss_latch"], "daily_loss_latch")
            old = result["days"].get(day)
            if old and not math.isclose(old["day_start_equity"], start, abs_tol=0.01):
                raise RiskError("conflicting day-start equity")
            result["days"][day] = {"day_start_equity": old["day_start_equity"] if old else start,
                                    "daily_loss_latch": latch or bool(old and old["daily_loss_latch"])}
    return result


def account_gate(job):
    nav = number(job.get("net_assets"), "net_assets", 0)
    day = to_et(timestamp(job["now_utc"])).date().isoformat()
    state = merge_state({}, job.get("state", {}))
    saved = state["days"].get(day)
    source = "persisted" if saved else "broker-derived approximation"
    floor = state["floor_latch"] or nav < 75000
    try:
        start = saved["day_start_equity"] if saved else nav - number(job.get("today_realized"), "today_realized") - number(job.get("unrealized"), "unrealized")
        if start <= 0:
            raise RiskError("day-start equity must be positive")
    except RiskError:
        return {"entries_allowed": False, "manage_positions": True, "flatten": floor,
                "reasons": ["day-start equity unavailable"], "day_start_equity": None,
                "day_start_source": "unavailable", "daily_return": None, "exit_reserve": None,
                "state": merge_state(state, {"floor_latch": floor})}
    daily = bool(saved and saved["daily_loss_latch"]) or nav <= start * 0.92
    state = merge_state(state, {"days": {day: {"day_start_equity": start, "daily_loss_latch": daily}}, "floor_latch": floor})
    orders = count(job.get("orders_today"), "orders_today")
    positions = count(job.get("position_count"), "position_count")
    pending = count(job.get("pending_entry_count"), "pending_entry_count")
    reserve = max(40, 7 * (positions + pending + 1))
    reasons = []
    if boolean(job.get("kill"), "kill"):
        reasons.append("manual kill")
    if daily:
        reasons.append("daily loss latch")
    if floor:
        reasons.append("floor latch")
    if orders + 2 + reserve >= 200:
        reasons.append("exit order reserve")
    if positions + pending >= 6:
        reasons.append("position cap")
    return {"entries_allowed": not reasons, "manage_positions": True, "flatten": floor,
            "reasons": reasons, "day_start_equity": start, "day_start_source": source,
            "daily_return": (nav - start) / start, "exit_reserve": reserve, "state": state}


def size(job):
    gate = account_gate(job)
    if not gate["entries_allowed"]:
        return {"quantity": 0, "gate": gate}
    if job.get("ticker") not in MAG7 or job.get("instrument") not in ("STOCK", "CALL", "SHORT"):
        raise RiskError("only Mag7 stock, call or short entries")
    setup = job.get("setup_family")
    if setup not in ("TREND", "SCALP"):
        raise RiskError("entry setup missing")
    if count(job.get("entries_today"), "entries_today"):
        return {"quantity": 0, "reason": "one alpha entry per underlying per day", "gate": gate}
    equity = number(job["net_assets"], "net_assets", 0.000001)
    entry = number(job.get("entry"), "entry", 0.000001)
    cash = number(job.get("cash_available"), "cash_available", 0)
    name_room = max(0, 0.35 * equity - number(job.get("name_exposure"), "name_exposure", 0))
    scale = 0.5 if setup == "SCALP" else 1.0
    if setup == "TREND" and boolean(job.get("qqq_weak"), "qqq_weak"):
        scale *= 0.5
    if job["instrument"] == "CALL":
        if boolean(job.get("iv_rich_or_event"), "iv_rich_or_event"):
            scale *= 0.5
        allocation = min(5000, 0.05 * equity) * scale
        room = max(0, 25000 - number(job.get("open_pending_premium"), "open_pending_premium", 0))
        unit = entry * 100
        budget = min(allocation, room, cash, name_room)
    elif job["instrument"] == "SHORT":
        stop = number(job.get("initial_stop"), "initial_stop", 0.000001)
        if stop <= entry:
            raise RiskError("short stop must be above entry")
        risk_budget = equity * 0.01 * scale
        unit = entry
        budget = min(name_room, risk_budget / (stop - entry) * entry)
    else:
        stop = number(job.get("initial_stop"), "initial_stop", 0.000001)
        if stop >= entry:
            raise RiskError("stock stop must be below entry")
        risk_budget = equity * 0.01 * scale
        unit = entry
        budget = min(cash, name_room, risk_budget / (entry - stop) * entry)
    quantity = int((Decimal(str(budget)) / Decimal(str(unit))).to_integral_value(rounding=ROUND_FLOOR))
    return {"quantity": quantity, "cost": quantity * unit, "allocation_factor": scale, "gate": gate}


def ratchet(entry, high, initial):
    gain = high / entry - 1
    stop = initial
    if gain >= 0.1 - 1e-12:
        stop = max(stop, entry)
    if gain >= 0.2 - 1e-12:
        stop = max(stop, entry * (1 + min(gain, 0.3) - 0.05))
    if gain >= 0.3 - 1e-12:
        stop = max(stop, entry * (1 + gain - 0.07))
    return stop


def ratchet_short(entry, low, initial):
    gain = 1 - low / entry
    stop = initial
    if gain >= 0.1 - 1e-12:
        stop = min(stop, entry)
    if gain >= 0.2 - 1e-12:
        stop = min(stop, entry * (1 - (min(gain, 0.3) - 0.05)))
    if gain >= 0.3 - 1e-12:
        stop = min(stop, entry * (1 - (gain - 0.07)))
    return stop


def manage(job):
    setup = family(job.get("setup_family"))
    instrument = job.get("instrument")
    if instrument not in ("STOCK", "CALL", "SHORT"):
        return {"action": "EXIT", "reason": "legacy or unsupported instrument", "setup_family": setup}
    now = timestamp(job["now_utc"])
    try:
        filled = timestamp(job.get("fill_time"))
        if filled > now:
            raise RiskError("future fill")
    except RiskError:
        return {"action": "EXIT", "reason": "actual fill time unavailable", "setup_family": setup}
    try:
        entry = number(job.get("fill_price"), "fill_price", 0.000001)
    except RiskError:
        return {"action": "EXIT", "reason": "fill price unavailable", "setup_family": setup}
    bid, ask = fresh_quote(job["quote"], job["now_utc"])
    if instrument == "CALL":
        initial = entry * (0.8 if setup == "SCALP" else 0.65)
        target_gain = 0.2 if setup == "SCALP" else number(job.get("base_target_gain"), "base_target_gain", 0.3)
        if setup == "TREND" and target_gain > 0.6:
            raise RiskError("base target above 60 percent")
        target = entry * (1 + target_gain)
    elif instrument == "SHORT":
        try:
            initial = number(job.get("setup_stop"), "setup_stop", 0.000001)
        except RiskError:
            return {"action": "EXIT", "reason": "setup stop unavailable", "setup_family": setup}
        if initial <= entry:
            return {"action": "EXIT", "reason": "invalid reconstructable setup stop", "setup_family": setup}
        target = entry - (0.75 if setup == "SCALP" else 2) * (initial - entry)
    else:
        try:
            initial = number(job.get("setup_stop"), "setup_stop", 0.000001)
        except RiskError:
            return {"action": "EXIT", "reason": "setup stop unavailable", "setup_family": setup}
        if initial >= entry:
            return {"action": "EXIT", "reason": "invalid reconstructable setup stop", "setup_family": setup}
        target = entry + (0.75 if setup == "SCALP" else 2) * (entry - initial)
    stop = initial
    proxy = None
    monotonic = setup == "SCALP"
    if setup == "TREND":
        closes = []
        for bar in job.get("bars_since_fill", []):
            end = timestamp(bar["end"])
            if filled <= end <= now:
                closes.append(number(bar["close"], "close", 0.000001))
        if not boolean(job.get("history_complete"), "history_complete"):
            return {"action": "EXIT", "reason": "since-fill close history unavailable", "setup_family": setup}
        try:
            haircut = number(job.get("fill_half_spread"), "fill_half_spread", 0)
        except RiskError:
            return {"action": "EXIT", "reason": "fixed fill-time haircut unavailable", "setup_family": setup}
        if instrument == "SHORT":
            proxy = min([entry] + closes) + haircut
            stop = ratchet_short(entry, min(entry, proxy), initial)
            if boolean(job.get("momentum_fading"), "momentum_fading"):
                stop = min(stop, ask + entry * 0.03)
            saved = job.get("highest_enforced_stop")
            if saved is not None:
                stop = min(stop, number(saved, "highest_enforced_stop", 0))
                monotonic = True
        else:
            proxy = max([entry] + closes) - haircut
            stop = ratchet(entry, max(entry, proxy), initial)
            if boolean(job.get("momentum_fading"), "momentum_fading"):
                stop = max(stop, bid - entry * 0.03)
            saved = job.get("highest_enforced_stop")
            if saved is not None:
                stop = max(stop, number(saved, "highest_enforced_stop", 0))
                monotonic = True
        if instrument == "CALL" and boolean(job.get("strong_fresh_signal"), "strong_fresh_signal"):
            existing = number(job.get("existing_target", target), "existing_target", 0)
            target = min(entry * (1 + target_gain + 0.2), max(target, existing) + entry * 0.1)
        elif instrument == "SHORT" and job.get("existing_target") is not None:
            target = min(target, max(number(job["existing_target"], "existing_target", 0),
                                     entry * (1 - target_gain - 0.2)))
        elif job.get("existing_target") is not None:
            target = max(target, min(number(job["existing_target"], "existing_target", 0),
                                    entry * (1 + target_gain + 0.2) if instrument == "CALL" else target))
    mark = ask if instrument == "SHORT" else bid
    if mark >= stop if instrument == "SHORT" else mark <= stop:
        action, reason = "EXIT", "software stop breached"
    elif mark <= target if instrument == "SHORT" else mark >= target:
        action, reason = "EXIT", "take-profit reached; reconcile resting target first"
    elif setup == "SCALP" and (now - filled).total_seconds() >= 1800:
        action, reason = "EXIT", "30-minute scalp deadline"
    elif boolean(job.get("setup_invalidated"), "setup_invalidated"):
        action, reason = "EXIT", "setup invalidation"
    else:
        action, reason = "HOLD", "continue management"
    return {"action": action, "reason": reason, "setup_family": setup, "stop": stop,
            "initial_stop": initial, "target": target, "highest_enforced_stop": stop, "high_water_proxy": proxy,
            "monotonic_verified": monotonic, "stop_source": "persisted envelope" if monotonic and setup == "TREND" else "close/fixed-fill-spread approximation" if setup == "TREND" else "fixed scalp stop"}


def reconcile(job):
    quantity = count(job.get("position_quantity"), "position_quantity")
    orders = job.get("open_orders")
    if not isinstance(orders, list):
        return {"action": "RECONCILE", "reason": "open orders unknown; never duplicate an exit"}
    if job.get("submit_unknown"):
        return {"action": "RECONCILE", "reason": "resolve previous submission before mutation"}
    ids = [o.get("order_id") for o in orders]
    if any(not isinstance(i, str) or not i for i in ids) or len(ids) != len(set(ids)):
        raise RiskError("invalid order identities")
    if quantity == 0:
        return {"action": "CANCEL" if orders else "NONE", "order_ids": ids}
    if job.get("exit_now"):
        return {"action": "CANCEL" if orders else "EXIT", "order_ids": ids, "quantity": quantity}
    target = number(job.get("target"), "target", 0.000001)
    matching = [o for o in orders if o.get("side") == "SELL" and o.get("type") == "LIMIT"
                and o.get("remaining_quantity") == quantity and o.get("price") == target]
    if len(orders) == 1 and matching:
        return {"action": "NONE", "order_ids": ids}
    return {"action": "CANCEL" if orders else "TARGET", "order_ids": ids,
            "quantity": quantity, "price": target}


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise RiskError("duplicate JSON key")
        result[key] = value
    return result


def consistent(row):
    side = row["side"]
    prices = ("limit_price", "stop_price", "target_price")
    if side == "HOLD":
        if any(row.get(key) is not None for key in prices):
            raise RiskError("HOLD line carries trade prices")
        return
    if side == "CALL":
        if any(row.get(key) is not None for key in prices):
            raise RiskError("CALL line carries stock prices")
        option = row.get("option") or {}
        if option.get("type") != "CALL":
            raise RiskError("CALL line without a call contract")
        number(option.get("limit"), "option limit", 0.000001)
        return
    entry = number(row.get("limit_price"), "limit_price", 0.000001)
    stop = number(row.get("stop_price"), "stop_price", 0.000001)
    target = number(row.get("target_price"), "target_price", 0.000001)
    if not stop < entry < target:
        raise RiskError("entry, stop and target are not ordered")
    assertions = row.get("assertions")
    if not isinstance(assertions, dict):
        raise RiskError("entry without scanner assertions")
    setup = row.get("setup_family")
    if setup not in ("TREND", "SCALP") or assertions.get("trend" if setup == "TREND" else "scalp") is not True:
        raise RiskError("entry setup does not match its assertions")
    multiple = 2 if setup == "TREND" else 0.75
    if abs((target - entry) / (entry - stop) - multiple) > 0.05:
        raise RiskError("target is not the configured multiple of risk")


def validate(job):
    try:
        text = job["text"]
        if not isinstance(text, str):
            raise RiskError("proposal text must be a string")
        rows = [json.loads(line, object_pairs_hook=unique_object,
                           parse_constant=lambda x: (_ for _ in ()).throw(RiskError("nonfinite JSON")))
                for line in text.splitlines() if line.strip()]
        if len(rows) != 7 or any(not isinstance(row, dict) for row in rows):
            raise RiskError("exactly seven proposal objects required")
        if {r.get("ticker") for r in rows} != set(MAG7):
            raise RiskError("duplicate, missing or unknown ticker")
        expected = job.get("expected")
        if (not isinstance(expected, list) or len(expected) != 7
                or any(not isinstance(r, dict) for r in expected)
                or {r.get("ticker") for r in expected} != set(MAG7)):
            raise RiskError("canonical code output missing")
        canonical = {r["ticker"]: r for r in expected}
        for row in rows:
            if row.get("status") == "ERROR":
                raise RiskError("scanner data error: " + str(row.get("reason", "unavailable")))
            if row.get("agent") != "Scout" or row.get("side") not in ("BUY", "CALL", "HOLD"):
                raise RiskError("unknown action or author")
            cycle = row.get("cycle_id")
            if not isinstance(cycle, str) or cycle.strip().lower() in ("", "unknown", "none", "null"):
                raise RiskError("proposal cycle_id is missing or unknown")
            if row["side"] != "HOLD" and row.get("setup_family") not in ("TREND", "SCALP"):
                raise RiskError("entry missing setup")
            consistent(row)
            if json.dumps(row, sort_keys=True, allow_nan=False) != json.dumps(canonical[row["ticker"]], sort_keys=True, allow_nan=False):
                raise RiskError("proposal contradicts canonical scanner/selector output")
            age = (timestamp(job["now_utc"]) - timestamp(cycle)).total_seconds()
            if not 0 <= age <= 120:
                raise RiskError("proposal stale or in future")
        if len({r["cycle_id"] for r in rows}) != 1:
            raise RiskError("mixed proposal cycles")
        flat = job.get("position_count") == 0 and type(job.get("position_count")) is int
        reconciled = job.get("reconciled") is True
        quiet = flat and reconciled and all(r["side"] == "HOLD" for r in rows)
        return {"status": "VALID", "quiet": quiet, "guard_required": not quiet,
                "entries": sum(r["side"] != "HOLD" for r in rows)}
    except (KeyError, TypeError, ValueError, RiskError) as exc:
        return {"status": "ERROR", "quiet": False, "guard_required": True, "reason": str(exc)}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("gate", "size", "manage", "reconcile", "validate", "merge"))
    parser.add_argument("--input", required=True)
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    try:
        with open(args.input, encoding="utf-8") as handle:
            job = json.load(handle)
        functions = {"gate": account_gate, "size": size, "manage": manage,
                     "reconcile": reconcile, "validate": validate,
                     "merge": lambda j: merge_state(j["current"], j["update"])}
        result = functions[args.operation](job)
        text = json.dumps(result, allow_nan=False, separators=(",", ":"))
        if args.output:
            with open(args.output, "w", encoding="utf-8") as handle:
                handle.write(text + "\n")
        print(text)
        return 0
    except (OSError, ValueError, KeyError, TypeError, ScanError) as exc:
        print(json.dumps({"status": "ERROR", "quiet": False, "guard_required": True, "reason": str(exc)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())


CARRY_RATE = {"SHORT": 0.06, "LONG": 0.048}


def interest(positions, orders, now):
    """Accrued overnight carry: 6%/yr on short notional, 4.8%/yr on long."""
    index = {o.get("order_id"): o for o in orders}
    total = 0.0
    rows = []
    for p in positions:
        if not p.get("quantity"):
            continue
        entry = index.get(p.get("entry_order_id")) or {}
        fill = entry.get("fill_time")
        if not fill:
            continue
        hours = max(0.0, (timestamp(now) - timestamp(fill)).total_seconds() / 3600.0)
        rate = CARRY_RATE["SHORT" if p.get("side") == "SHORT" else "LONG"]
        charge = round(p["cost_basis"] * rate * hours / 8760.0, 2)
        if charge <= 0:
            continue
        total += charge
        rows.append({"symbol": p["symbol"], "side": p["side"], "hours": round(hours, 2),
                     "rate": rate, "charge": charge})
    return round(total, 2), rows
