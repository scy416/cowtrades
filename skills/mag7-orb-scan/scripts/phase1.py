#!/usr/bin/env python3
import argparse
import json
import math
import re
import statistics
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import sys
from datetime import date, timedelta

from scan import MAG7, ScanError, parse_ts, to_et
from risk import RiskError, boolean, count, fresh_quote, number, timestamp, validate

VERSION = "3.0.0-candidate"


def window(now):
    local = to_et(timestamp(now))
    return (date(2026, 11, 18) <= local.date() <= date(2026, 11, 27)
            and local.weekday() < 5 and local.date() != date(2026, 11, 26)
            and (10, 0) <= (local.hour, local.minute)
            < ((12, 0) if local.date() == date(2026, 11, 27) else (15, 0)))


def tick_price(value, tick, up):
    price = Decimal(str(value))
    increment = Decimal(str(tick))
    return float((price / increment).to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR) * increment)


def candles(rows, minutes, now):
    if not isinstance(rows, list):
        raise RiskError("bar array missing")
    result = []
    seen = set()
    now = timestamp(now)
    for row in rows:
        if not isinstance(row, dict):
            raise RiskError("bar must be an object")
        end = timestamp(row["end"])
        if end in seen:
            raise RiskError("duplicate bar timestamp")
        seen.add(end)
        if end.minute % minutes or end.second or end.microsecond:
            raise RiskError("bar timestamp not on close boundary")
        if end > now or row.get("closed") is False:
            continue
        local = to_et(end)
        close_hour = 13 if local.date() == date(2026, 11, 27) else 16
        if not (9, 30) < (local.hour, local.minute) <= (close_hour, 0):
            continue
        bar = {key: number(row.get(key), key, 0.000001) for key in ("open", "high", "low", "close")}
        if not bar["low"] <= min(bar["open"], bar["close"]) <= max(bar["open"], bar["close"]) <= bar["high"]:
            raise RiskError("inconsistent OHLC")
        bar.update(end=end, volume=number(row.get("volume"), "volume", 0),
                   turnover=number(row.get("turnover"), "turnover", 0))
        if (local.date() == to_et(now).date() and bar["volume"]
                and not bar["low"] - 0.01 <= bar["turnover"] / bar["volume"] <= bar["high"] + 0.01):
            raise RiskError("turnover/volume outside bar range; verify units")
        result.append(bar)
    return sorted(result, key=lambda b: b["end"])


def session_bars(bars, now, minutes):
    local = to_et(timestamp(now))
    rows = [b for b in bars if to_et(b["end"]).date() == local.date()]
    start = local.replace(hour=9, minute=30, second=0, microsecond=0)
    expected = int((local - start).total_seconds() // (minutes * 60))
    if len(rows) != expected or not rows:
        raise RiskError("incomplete current RTH bars")
    for index, bar in enumerate(rows, 1):
        if to_et(bar["end"]) != start + timedelta(minutes=minutes * index):
            raise RiskError("gap in RTH bars")
    return rows


def vwap(bars):
    volume = sum(b["volume"] for b in bars)
    if volume <= 0:
        raise RiskError("zero VWAP volume")
    return sum(b["turnover"] for b in bars) / volume


def rsi(closes):
    if len(closes) < 100:
        raise RiskError("RSI needs at least 100 closed five-minute bars")
    changes = [b - a for a, b in zip(closes, closes[1:])]
    gain = sum(max(x, 0) for x in changes[:14]) / 14
    loss = sum(max(-x, 0) for x in changes[:14]) / 14
    for value in changes[14:]:
        gain = (gain * 13 + max(value, 0)) / 14
        loss = (loss * 13 + max(-value, 0)) / 14
    return 50 if gain == loss == 0 else 100 if loss == 0 else 100 - 100 / (1 + gain / loss)


def event_check(events, now):
    age = (timestamp(now) - timestamp(events["checked_at"])).total_seconds()
    if not 0 <= age <= 900 or not events.get("sources"):
        raise RiskError("event evidence missing or stale")
    boolean(events.get("earnings_clear"), "earnings_clear")
    boolean(events.get("calendar_checked"), "calendar_checked")
    boolean(events.get("scheduled_event"), "scheduled_event")
    if events.get("headline") not in ("positive", "neutral", "negative"):
        raise RiskError("headline judgment unavailable")
    return events["earnings_clear"] and events["calendar_checked"] and events["headline"] != "negative"


def scan_one(ticker, data, qqq, now):
    quote = data["quote"]
    bid, ask = fresh_quote(quote, now)
    last = number(quote.get("last"), "last", 0.000001)
    bars = candles(data.get("bars_15m"), 15, now)
    today = session_bars(bars, now, 15)
    if len(today) < 3:
        raise RiskError("no closed post-opening-range trigger")
    current, prior = today[-1], today[-2]
    before = [b for b in bars if b["end"] < current["end"]]
    if len(before) < 20:
        raise RiskError("20 prior fifteen-minute ranges unavailable")
    average_range = statistics.mean(b["high"] - b["low"] for b in before[-20:])
    if average_range <= 0:
        raise RiskError("zero average range")
    or_high = max(b["high"] for b in today[:2])
    or_low = min(b["low"] for b in today[:2])
    vw = vwap(today)
    previous_vw = vwap(today[:-1])
    qbid, qask = fresh_quote(qqq["quote"], now)
    qbars = session_bars(candles(qqq.get("bars_15m"), 15, now), now, 15)
    qlast = number(qqq["quote"].get("last"), "QQQ last", 0.000001)
    qvw = vwap(qbars)
    relative = ((last / today[0]["open"] - 1) - (qlast / qbars[0]["open"] - 1)) * 100
    historical = [b for b in bars if to_et(b["end"]).date() < to_et(current["end"]).date()
                  and to_et(b["end"]).time() == to_et(current["end"]).time()]
    volume_ratio = None
    if len(historical) >= 10:
        mean_volume = statistics.mean(b["volume"] for b in historical[-10:])
        if mean_volume > 0:
            volume_ratio = current["volume"] / mean_volume
    breakout = (prior["close"] <= or_high < current["close"]
                and volume_ratio is not None and volume_ratio >= 1.5)
    touches = [level for level in (previous_vw, or_high)
               if abs(current["low"] - level) <= average_range * 0.25
               and prior["close"] > level and current["close"] > level]
    pullback = bool(touches) and current["close"] > current["open"]
    trend = (current["close"] > vw > previous_vw and last > vw
             and relative >= 0.5 and (breakout or pullback))
    five = candles(data.get("bars_5m"), 5, now)
    session_bars(five, now, 5)
    strength = rsi([b["close"] for b in five])
    previous_low = number(data.get("prior_day_low"), "prior_day_low", 0.000001)
    round_support = math.floor(current["low"] / 5 + 0.5) * 5
    near_support = any(abs(current["low"] - level) <= average_range * 0.25
                       for level in (or_low, previous_low, round_support))
    reversal = current["close"] > prior["high"] or (prior["close"] < or_low <= current["close"])
    scalp = (current["low"] <= vw - 1.5 * average_range and strength < 30
             and near_support and reversal)
    assertions = {"or_high": or_high, "or_low": or_low, "vwap": vw, "previous_vwap": previous_vw,
                  "average_range": average_range, "rsi14_5m": strength, "relative_strength_pp": relative,
                  "volume_ratio": volume_ratio, "qqq_vwap": qvw, "qqq_weak": qlast < qvw,
                  "breakout": breakout, "pullback": pullback, "near_support": near_support,
                  "reversal": reversal, "trend": trend, "scalp": scalp,
                  "trigger_close": current["close"], "trigger_end": current["end"].isoformat()}
    if trend and scalp:
        raise RiskError("contradictory setup families")
    setup = "TREND" if trend else "SCALP" if scalp else None
    reason = "no qualifying bullish setup"
    entry, stop, target = None, None, None
    if setup:
        tick = number(data.get("stock_tick_size"), "stock_tick_size", 0.000001)
        stop = tick_price(Decimal(str(current["low"])) - Decimal(str(tick)), tick, False)
        entry = tick_price(Decimal(str(ask)) * Decimal("1.0005"), tick, True)
        if entry > current["close"] + average_range * 0.25 or not 0 < stop < entry:
            setup, reason = None, "setup invalidation or chase beyond quarter average range"
        else:
            target = entry + (2 if setup == "TREND" else 0.75) * (entry - stop)
            target = tick_price(round(target, 10), tick, False)
            reason = "%s: %s; relative strength %.6f pp; RSI %.6f" % (
                setup, "ORH volume breakout" if breakout and trend else "rising VWAP/ORH pullback" if trend else "oversold support reversal", relative, strength)
    if count(data.get("entries_today"), "entries_today"):
        setup, reason = None, "underlying already entered today"
    if not event_check(data["events"], now):
        setup, reason = None, "earnings/calendar/headline check failed"
    if not setup:
        entry = stop = target = None
    return {"cycle_id": timestamp(now).isoformat(), "agent": "Scout", "ticker": ticker,
            "side": "BUY" if setup else "HOLD", "status": "OK", "setup_family": setup,
            "limit_price": entry, "stop_price": stop, "target_price": target,
            "quote_ts": timestamp(quote["ts"]).isoformat(), "reason": reason,
            "assertions": assertions, "events": data["events"], "option": None}


def scan(job):
    now = job["now_utc"]
    rows = []
    for ticker in MAG7:
        try:
            if not window(now):
                raise RiskError("outside competition entry window")
            rows.append(scan_one(ticker, job["tickers"][ticker], job["tickers"]["QQQ"], now))
        except (KeyError, TypeError, ValueError, ScanError) as exc:
            rows.append({"cycle_id": timestamp(now).isoformat(), "agent": "Scout", "ticker": ticker,
                         "side": "HOLD", "status": "ERROR" if window(now) else "CLOSED", "setup_family": None, "limit_price": None,
                         "stop_price": None, "target_price": None, "quote_ts": None,
                         "reason": str(exc), "assertions": None, "events": None, "option": None})
    return rows


def realized_volatility(closes, periods):
    if len(closes) < periods + 1:
        raise RiskError("adjusted daily history incomplete")
    values = [number(x, "adjusted close", 0.000001) for x in closes[-periods - 1:]]
    returns = [math.log(b / a) for a, b in zip(values, values[1:])]
    return statistics.stdev(returns) * math.sqrt(252)


def call_value(spot, strike, iv, days, rate):
    if days <= 0:
        return max(0, spot - strike)
    t = days / 365
    if iv <= 0:
        return max(0, spot - strike * math.exp(-rate * t))
    sigma = iv * math.sqrt(t)
    d1 = (math.log(spot / strike) + (rate + iv * iv / 2) * t) / sigma
    d2 = d1 - sigma
    cdf = lambda x: (1 + math.erf(x / math.sqrt(2))) / 2
    return spot * cdf(d1) - strike * math.exp(-rate * t) * cdf(d2)


def planned_breakeven(spot, strike, iv, remaining_days, rate, debit):
    low, high = 0.000001, max(spot, strike, debit) * 4
    if call_value(high, strike, iv, remaining_days, rate) < debit:
        raise RiskError("breakeven outside search bounds")
    for _ in range(80):
        mid = (low + high) / 2
        if call_value(mid, strike, iv, remaining_days, rate) < debit:
            low = mid
        else:
            high = mid
    return high


def select(job):
    proposal = job["proposal"]
    if proposal.get("side") != "BUY" or proposal.get("ticker") not in MAG7:
        raise RiskError("selector requires canonical bullish stock proposal")
    now = timestamp(job["now_utc"])
    day = to_et(now).date()
    setup = proposal["setup_family"]
    if setup not in ("TREND", "SCALP"):
        raise RiskError("setup missing")
    horizon = number(job.get("planned_exit_days"), "planned_exit_days", 0.000001)
    if horizon > 1 or (setup == "SCALP" and horizon > 30 / 1440 + 1e-12):
        raise RiskError("planned exit horizon violates intraday/scalp deadline")
    closes = job.get("adjusted_daily_closes")
    if not isinstance(closes, list):
        raise RiskError("adjusted daily closes missing")
    rv10, rv20 = realized_volatility(closes, 10), realized_volatility(closes, 20)
    rv = (rv10 + rv20) / 2
    spot = number(job.get("spot"), "spot", 0.000001)
    rate = number(job.get("risk_free_rate"), "risk_free_rate")
    fee = number(job.get("round_trip_cost_per_share"), "round_trip_cost_per_share", 0)
    eligible, rejected = [], []
    contracts = job.get("contracts")
    if not isinstance(contracts, list):
        raise RiskError("chain missing")
    low_delta, high_delta = (0.60, 0.75) if setup == "SCALP" else (0.45, 0.65)
    max_days = 14 if setup == "SCALP" else 21
    for row in contracts:
        if not isinstance(row, dict):
            rejected.append({"code": None, "reason": "contract must be an object"})
            continue
        try:
            if row.get("type") != "CALL" or row.get("underlying") != proposal["ticker"]:
                raise RiskError("not matching long call")
            if row.get("standard") is not True or row.get("multiplier") != 100:
                raise RiskError("nonstandard contract")
            expiry = date.fromisoformat(row["expiry"])
            days = (expiry - day).days
            if not 7 <= days <= max_days or (setup == "TREND" and expiry.isocalendar()[:2] == day.isocalendar()[:2]):
                raise RiskError("expiry outside setup window")
            delta = number(row.get("delta"), "delta", low_delta)
            if delta > high_delta:
                raise RiskError("delta outside setup band")
            bid, ask = fresh_quote(row, job["now_utc"])
            mid = (bid + ask) / 2
            spread = (ask - bid) / mid
            if spread > 0.05 + 1e-12 or number(row.get("open_interest"), "open_interest", 0) < 500:
                raise RiskError("liquidity")
            iv = number(row.get("iv"), "iv", 0.000001)
            if row.get("iv_unit") == "percent":
                iv /= 100
            elif row.get("iv_unit") != "decimal":
                raise RiskError("IV units missing")
            strike = number(row.get("strike"), "strike", 0.000001)
            code = re.fullmatch(r"US\.([A-Z]+)(\d{6})C(\d+)", str(row.get("code", "")))
            if (not code or code[1] != proposal["ticker"] or code[2] != expiry.strftime("%y%m%d")
                    or Decimal(code[3]) / 1000 != Decimal(str(strike))):
                raise RiskError("contract code disagrees with underlying/expiry/strike")
            tick = number(row.get("tick_size"), "tick_size", 0.000001)
            limit = tick_price(Decimal(str(bid)) * Decimal("0.25") + Decimal(str(ask)) * Decimal("0.75"), tick, True)
            event = boolean(proposal["events"].get("scheduled_event"), "scheduled_event")
            rich = iv > 1.2 * rv or event
            stressed_iv = min(iv, rv) if rich and rv > 0 else iv * 0.9
            required_spot = planned_breakeven(spot, strike, stressed_iv, days - horizon, rate, limit + fee + (ask - bid) / 2)
            expected_move = spot * iv * math.sqrt(horizon / 365)
            fraction = max(0, required_spot - spot) / expected_move
            if fraction > 0.7:
                raise RiskError("planned-exit breakeven exceeds 70 percent of expected move")
            modeled_upside = call_value(spot + expected_move, strike, stressed_iv, days - horizon, rate)
            target_gain = 0.2 if setup == "SCALP" else min(0.6, max(0.3, (modeled_upside - fee - (ask - bid) / 2) / limit - 1))
            eligible.append({**row, "limit": limit, "iv_decimal": iv, "rv10": rv10, "rv20": rv20,
                             "iv_to_rv": iv / rv if rv else None, "iv_rich_or_event": rich,
                             "expected_expiry_move": spot * iv * math.sqrt(days / 365),
                             "expected_planned_move": expected_move, "planned_breakeven": required_spot,
                             "expiry_breakeven": strike + limit + fee, "breakeven_fraction": fraction,
                             "stressed_iv": stressed_iv, "base_target_gain": target_gain,
                             "spread_fraction": spread, "expiry_days": days})
        except (KeyError, TypeError, ValueError, ScanError) as exc:
            rejected.append({"code": row.get("code"), "reason": str(exc)})
    if not eligible:
        return {"proposal": proposal, "selection": "STOCK", "reason": "no qualifying call; explicit stock proposal retained",
                "rv10": rv10, "rv20": rv20, "rejected": rejected}
    chosen = min(eligible, key=lambda c: (abs(c["delta"] - (0.675 if setup == "SCALP" else 0.55)), c["spread_fraction"], c["code"]))
    result = {**proposal, "side": "CALL", "limit_price": None, "stop_price": None, "target_price": None,
              "option": chosen, "reason": proposal["reason"] + "; liquid call passes planned-horizon IV stress"}
    return {"proposal": result, "selection": "CALL", "rejected": rejected}


def audit(job):
    expected = scan(job["scanner_input"])
    options = job.get("option_inputs", {})
    if not isinstance(options, dict) or set(options) - set(MAG7):
        raise RiskError("unexpected option input")
    for index, row in enumerate(expected):
        if row["ticker"] in options:
            if row["side"] != "BUY":
                raise RiskError("option selector input without a bullish setup")
            raw = options[row["ticker"]]
            if not isinstance(raw, dict):
                raise RiskError("option input must be an object")
            expected[index] = select({**raw, "proposal": row, "now_utc": job["scanner_input"]["now_utc"]})["proposal"]
    return validate({"text": job["text"], "expected": expected, "now_utc": job["now_utc"],
                     "position_count": job.get("position_count"), "reconciled": job.get("reconciled")})


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("scan", "select", "audit", "window"))
    parser.add_argument("--input")
    parser.add_argument("--now")
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    try:
        if args.operation == "window":
            result = {"open": window(args.now), "now_utc": timestamp(args.now).isoformat(), "version": VERSION}
        else:
            with open(args.input, encoding="utf-8") as handle:
                job = json.load(handle)
            result = {"scan": scan, "select": select, "audit": audit}[args.operation](job)
        text = "\n".join(json.dumps(r, allow_nan=False, separators=(",", ":")) for r in result) if args.operation == "scan" else json.dumps(result, allow_nan=False, separators=(",", ":"))
        if args.output:
            with open(args.output, "w", encoding="utf-8") as handle:
                handle.write(text + "\n")
        print(text)
        return 0
    except (OSError, TypeError, ValueError, KeyError, ScanError) as exc:
        print(json.dumps({"status": "ERROR", "quiet": False, "guard_required": True, "reason": str(exc)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
