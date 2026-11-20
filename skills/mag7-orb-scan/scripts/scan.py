#!/usr/bin/env python3
"""Mag 7 opening-range scan — deterministic, read-only, standard library only.

Applies PRD entry conditions 1-5 and 7 to one JSON snapshot of quotes and
today's 15-minute candles. Condition 6 (news) is not evaluated here: it needs a
headline judgement, so the caller runs it only for tickers this script passes.

Exit codes: 0 = scan completed (whatever the verdicts), 2 = bad input.
"""

import argparse
import json
import math
import sys
from datetime import date, datetime, timedelta, timezone

MAG7 = ("AAPL", "MSFT", "GOOGL", "AMZN", "NVDA", "META", "TSLA")
FILTER = "QQQ"
SYMBOLS = MAG7 + (FILTER,)

# November 2026 is EST (UTC-5); no DST change falls inside the competition window.
ET_OFFSET = timedelta(hours=-5)
SGT_OFFSET = timedelta(hours=8)

QUOTE_MAX_AGE_S = 120
WIDTH_MIN = 0.004
WIDTH_MAX = 0.025
CHASE_MAX = 0.010

# The clock is the market's, never the sandbox's. A system clock more than
# SKEW_MAX_MINUTES away from the market clock means one of the two is wrong and
# the scan must not guess which: no verdict, exit 2.
SKEW_MAX_MINUTES = 15
SKEW_FLAG_MINUTES = 2

# Bars carry their END time (moomoo time_key is the bar's close), so the first
# opening-range bar ends 09:45 ET and covers 09:30-09:45.
OR_FIRST_BAR = (9, 45)    # end of the 09:30-09:45 ET bar
OR_LAST_BAR = (10, 0)     # end of the 09:45-10:00 ET bar
BREAKOUT_AFTER = (10, 0)  # only bars ending after 10:00 ET can break out
WINDOW_OPEN = (10, 0)
WINDOW_CLOSE = (15, 0)
WINDOW_CLOSE_HALF_DAY = (12, 0)

MARKET_CLOSED = {date(2026, 11, 26)}
HALF_DAYS = {date(2026, 11, 27)}


class ScanError(Exception):
    """Malformed or missing input. Never a trading verdict."""


def _from_epoch(number, where):
    if not math.isfinite(number) or number <= 0:
        raise ScanError("%s: epoch value must be positive and finite, got %r" % (where, number))
    divisor = 1e9 if number >= 1e17 else 1e6 if number >= 1e14 else 1e3 if number >= 1e11 else 1
    seconds = number / divisor
    try:
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        raise ScanError("%s: epoch value %r is out of range" % (where, number))


def parse_ts(value, where):
    if isinstance(value, bool) or value is None:
        raise ScanError("%s: timestamp must be a string or epoch number, got %r" % (where, value))
    if isinstance(value, (int, float)):
        return _from_epoch(float(value), where)
    text = str(value).strip()
    if not text:
        raise ScanError("%s: empty timestamp" % where)
    # A command line hands numbers over as strings, so "1795108532128" must be
    # read as an epoch too, not just a JSON integer.
    try:
        return _from_epoch(float(text), where)
    except ValueError:
        pass
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ScanError("%s: unparseable timestamp %r" % (where, value))
    if parsed.tzinfo is None:
        raise ScanError("%s: timestamp %r has no timezone" % (where, value))
    return parsed.astimezone(timezone.utc)


def to_et(moment):
    return (moment + ET_OFFSET).replace(tzinfo=None)


def to_sgt(moment):
    return (moment + SGT_OFFSET).replace(tzinfo=None)


def et_clock_utc(day, hour, minute):
    """A wall-clock instant on `day` in ET, returned as an aware UTC datetime."""
    naive_et = datetime.combine(day, datetime.min.time()) + timedelta(hours=hour, minutes=minute)
    return (naive_et - ET_OFFSET).replace(tzinfo=timezone.utc)


def session_state(now_utc):
    """Condition 1: is regular-session entry open at this instant?"""
    now_et = to_et(now_utc)
    day = now_et.date()
    if day in MARKET_CLOSED:
        return False, "market closed (calendar)"
    if now_et.weekday() >= 5:
        return False, "market closed (weekend)"
    close_at = WINDOW_CLOSE_HALF_DAY if day in HALF_DAYS else WINDOW_CLOSE
    opened = now_et.replace(hour=WINDOW_OPEN[0], minute=WINDOW_OPEN[1], second=0, microsecond=0)
    closed = now_et.replace(hour=close_at[0], minute=close_at[1], second=0, microsecond=0)
    if now_et < opened:
        return False, "before entry window (opens %02d:%02d ET)" % WINDOW_OPEN
    if now_et > closed:
        return False, "after entry window (closed %02d:%02d ET)" % close_at
    return True, "inside entry window (%02d:%02d-%02d:%02d ET)" % (WINDOW_OPEN + close_at)


def require_mapping(value, where):
    if not isinstance(value, dict):
        raise ScanError("%s: expected an object, got %s" % (where, type(value).__name__))
    return value


def require_number(value, where):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ScanError("%s: expected a number, got %r" % (where, value))
    if not math.isfinite(value):
        raise ScanError("%s: expected a finite number" % where)
    return float(value)


def require_quote(block, where):
    quote = require_mapping(block, where)
    for field in ("last", "bid", "ask", "ts"):
        if field not in quote:
            raise ScanError("%s: missing %r" % (where, field))
    result = {
        "last": require_number(quote["last"], where + ".last"),
        "bid": require_number(quote["bid"], where + ".bid"),
        "ask": require_number(quote["ask"], where + ".ask"),
        "ts": parse_ts(quote["ts"], where + ".ts"),
    }
    if min(result["last"], result["bid"], result["ask"]) <= 0 or result["bid"] > result["ask"]:
        raise ScanError("%s: expected positive prices and bid <= ask" % where)
    return result


def require_bars(block, where, ticker, now_utc):
    raw = block.get("bars_15m")
    if not isinstance(raw, list) or not raw:
        raise ScanError("%s.bars_15m: expected a non-empty array for %s" % (where, ticker))
    bars = []
    for index, item in enumerate(raw):
        here = "%s.bars_15m[%d]" % (where, index)
        bar = require_mapping(item, here)
        for field in ("end", "open", "high", "low", "close"):
            if field not in bar:
                raise ScanError("%s: missing %r" % (here, field))
        if "closed" in bar and not isinstance(bar["closed"], bool):
            raise ScanError("%s.closed: expected true or false" % here)
        end = parse_ts(bar["end"], here + ".end")
        end_et = to_et(end)
        if end_et.minute % 15 or end_et.second or end_et.microsecond:
            raise ScanError("%s.end: %s is not a 15-minute bar boundary" % (here, end.strftime("%H:%M:%SZ")))
        bars.append({
            "end": end,
            "open": require_number(bar["open"], here + ".open"),
            "high": require_number(bar["high"], here + ".high"),
            "low": require_number(bar["low"], here + ".low"),
            "close": require_number(bar["close"], here + ".close"),
            "closed": end <= now_utc and bar.get("closed", True),
        })
    if len({bar["end"] for bar in bars}) != len(bars):
        raise ScanError("%s.bars_15m: duplicate bar end times for %s" % (where, ticker))
    return sorted(bars, key=lambda bar: bar["end"])


def opening_range(bars, ticker, now_utc):
    """The bars ending 09:45 and 10:00 ET, both closed. Returns (high, low)."""
    session_day = to_et(now_utc).date()
    found = []
    for hour, minute in (OR_FIRST_BAR, OR_LAST_BAR):
        target_utc = et_clock_utc(session_day, hour, minute)
        matches = [bar for bar in bars if bar["end"] == target_utc]
        if not matches:
            raise ScanError(
                "%s: opening-range bar ending %02d:%02d ET is missing" % (ticker, hour, minute))
        bar = matches[0]
        if not bar["closed"]:
            raise ScanError(
                "%s: opening-range bar ending %02d:%02d ET has not closed" % (ticker, hour, minute))
        found.append(bar)
    high, low = max(bar["high"] for bar in found), min(bar["low"] for bar in found)
    if not 0 < low <= high:
        raise ScanError("%s: opening range must satisfy 0 < low <= high" % ticker)
    return high, low


def post_opening_range(bars, now_utc):
    """Closed bars ending after 10:00 ET, the only ones that can break out."""
    cutoff = et_clock_utc(to_et(now_utc).date(), BREAKOUT_AFTER[0], BREAKOUT_AFTER[1])
    return [bar for bar in bars if bar["closed"] and bar["end"] > cutoff]


def latest_closed_breakout_bar(bars, now_utc):
    """Latest closed bar after 10:00 ET; the chase evidence."""
    candidates = post_opening_range(bars, now_utc)
    return candidates[-1] if candidates else None


def breakout_close(bars, now_utc):
    """Highest close among closed post-opening-range bars — the breakout test."""
    closes = [bar["close"] for bar in post_opening_range(bars, now_utc)]
    return max(closes) if closes else None


def breakdown_close(bars, now_utc):
    """Lowest close among closed post-opening-range bars — the short-side test."""
    closes = [bar["close"] for bar in post_opening_range(bars, now_utc)]
    return min(closes) if closes else None


def short_verdict(bars, now_utc, quote, or_high, or_low, width, qqq, entries_today):
    """Mirror of the long rule: a breakdown below the opening-range low."""
    out = {
        "pass": False,
        "failed_condition": None,
        "reason": None,
        "breakdown_close": None,
        "breakdown_end_et": None,
        "quote_last": quote["last"],
        "chase_below_pct": None,
        "or_high": or_high,
        "or_low": or_low,
        "or_width_pct": round(width * 100, 4),
        "qqq_price": qqq["quote"]["last"],
        "qqq_open_0930": qqq["open_0930"],
        "entries_today": entries_today,
    }
    out["chase_below_pct"] = round((or_low - quote["last"]) / or_low * 100, 4)

    breakdown = breakdown_close(bars, now_utc)
    if breakdown is None:
        out["failed_condition"] = 2
        out["reason"] = "no closed 15-minute bar ending after 10:00 ET"
        return out
    out["breakdown_close"] = breakdown
    lowest = min((bar for bar in post_opening_range(bars, now_utc)),
                 key=lambda bar: bar["close"])
    out["breakdown_end_et"] = to_et(lowest["end"]).strftime("%H:%M")
    if breakdown >= or_low:
        out["failed_condition"] = 2
        out["reason"] = "no closed 15-minute close below ORL %.2f (lowest close %.2f)" % (or_low, breakdown)
        return out
    if not (WIDTH_MIN <= width <= WIDTH_MAX):
        out["failed_condition"] = 3
        out["reason"] = "opening-range width %.3f%% outside %.1f%%-%.1f%%" % (
            width * 100, WIDTH_MIN * 100, WIDTH_MAX * 100)
        return out
    if quote["last"] < or_low * (1 - CHASE_MAX):
        out["failed_condition"] = 4
        out["reason"] = "chase %.3f%% below ORL, limit %.1f%%" % (
            out["chase_below_pct"], CHASE_MAX * 100)
        return out
    if qqq["quote"]["last"] >= qqq["open_0930"]:
        out["failed_condition"] = 5
        out["reason"] = "QQQ %.2f is not below its 09:30 open %.2f" % (
            qqq["quote"]["last"], qqq["open_0930"])
        return out
    if entries_today:
        out["failed_condition"] = 7
        out["reason"] = "%d entry already recorded today" % entries_today
        return out
    out["pass"] = True
    out["reason"] = "conditions 2-5 and 7 pass (short)"
    return out


def _seal(result):
    """Fold both directions into one verdict. `pass` stays the long-side answer."""
    long_pass = result["pass"]
    short_pass = result["short"]["pass"]
    result["any_pass"] = bool(long_pass or short_pass)
    result["side"] = "LONG" if long_pass else ("SHORT" if short_pass else "NONE")
    return result


def scan_ticker(ticker, entry, now_utc, qqq, entries_today):
    """One ticker's verdict. Records every number it used and the first failing condition."""
    where = "tickers.%s" % ticker
    result = {
        "ticker": ticker,
        "pass": False,
        "failed_condition": None,
        "reason": None,
        "or_high": None,
        "or_low": None,
        "or_width_pct": None,
        "last_15m_close": None,
        "last_15m_end_et": None,
        "quote_last": None,
        "chase_pct": None,
        "qqq_price": qqq["quote"]["last"],
        "qqq_open_0930": qqq["open_0930"],
        "qqq_pct": None,
        "quote_ts": None,
        "quote_age_s": None,
        "entries_today": entries_today,
        "side": "NONE",
        "any_pass": False,
        "short": {"pass": False, "failed_condition": None, "reason": "not evaluated"},
    }

    quote = require_quote(entry.get("quote"), where + ".quote")
    bars = require_bars(entry, where, ticker, now_utc)
    result["quote_last"] = quote["last"]
    result["quote_ts"] = quote["ts"].strftime("%Y-%m-%dT%H:%M:%SZ")
    age = (now_utc - quote["ts"]).total_seconds()
    result["quote_age_s"] = round(age, 1)

    if age > QUOTE_MAX_AGE_S:
        result["reason"] = "stale quote: %s old, limit %ds" % (result["quote_ts"], QUOTE_MAX_AGE_S)
        return _seal(result)
    if age < -5:
        result["reason"] = "quote timestamp is in the future: %s" % result["quote_ts"]
        return _seal(result)

    or_high, or_low = opening_range(bars, ticker, now_utc)
    result["or_high"] = or_high
    result["or_low"] = or_low
    width = (or_high - or_low) / or_high
    result["or_width_pct"] = round(width * 100, 4)
    result["chase_pct"] = round((quote["last"] - or_high) / or_high * 100, 4)

    breakout = breakout_close(bars, now_utc)
    latest = latest_closed_breakout_bar(bars, now_utc)
    if latest is not None:
        result["last_15m_close"] = latest["close"]
        result["last_15m_end_et"] = to_et(latest["end"]).strftime("%H:%M")

    qqq_pct = (qqq["quote"]["last"] - qqq["open_0930"]) / qqq["open_0930"] * 100
    result["qqq_pct"] = round(qqq_pct, 4)

    result["short"] = short_verdict(bars, now_utc, quote, or_high, or_low, width, qqq, entries_today)

    if breakout is None:
        result["failed_condition"] = 2
        result["reason"] = "no closed 15-minute bar ending after 10:00 ET"
        return _seal(result)
    if breakout <= or_high:
        result["failed_condition"] = 2
        result["reason"] = "no closed 15-minute close above ORH %.2f (best close %.2f)" % (or_high, breakout)
        return _seal(result)
    if not (WIDTH_MIN <= width <= WIDTH_MAX):
        result["failed_condition"] = 3
        result["reason"] = "opening-range width %.3f%% outside %.1f%%-%.1f%%" % (
            width * 100, WIDTH_MIN * 100, WIDTH_MAX * 100)
        return _seal(result)
    if quote["last"] > or_high * (1 + CHASE_MAX):
        result["failed_condition"] = 4
        result["reason"] = "chase %.3f%% above ORH, limit %.1f%%" % (result["chase_pct"], CHASE_MAX * 100)
        return _seal(result)
    if qqq["quote"]["last"] <= qqq["open_0930"]:
        result["failed_condition"] = 5
        result["reason"] = "QQQ %.2f is not above its 09:30 open %.2f" % (
            qqq["quote"]["last"], qqq["open_0930"])
        return _seal(result)
    if entries_today:
        result["failed_condition"] = 7
        result["reason"] = "%d entry already recorded today" % entries_today
        return _seal(result)

    result["pass"] = True
    result["reason"] = "conditions 2-5 and 7 pass"
    return _seal(result)


def load_market_clock(data, now_utc, system_clock):
    """Validate the market clock and measure its disagreement with the sandbox.

    `now_utc` is always the market clock. `market_clock_source` must name where
    it came from; `system_clock` is the sandbox's own reading and is used only
    to detect disagreement, never to decide anything.
    """
    source = data.get("market_clock_source")
    if not isinstance(source, str) or not source.strip():
        raise ScanError(
            "root: missing 'market_clock_source' — the scan needs the market clock's origin, "
            "never the sandbox clock")
    source = source.strip()
    clock = {
        "market_clock_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "market_clock_et": to_et(now_utc).strftime("%Y-%m-%d %H:%M:%S"),
        "market_clock_sgt": to_sgt(now_utc).strftime("%Y-%m-%d %H:%M:%S"),
        "market_clock_source": source,
        "system_clock_utc": None,
        "skew_minutes": None,
        "skew_flag": None,
    }
    if system_clock is None:
        clock["skew_flag"] = False
        return clock
    skew = (now_utc - system_clock).total_seconds() / 60.0
    clock["system_clock_utc"] = system_clock.strftime("%Y-%m-%dT%H:%M:%SZ")
    clock["skew_minutes"] = round(skew, 1)
    clock["skew_flag"] = abs(skew) > SKEW_FLAG_MINUTES
    if abs(skew) > SKEW_MAX_MINUTES:
        raise ScanError(
            "market clock %s (%s) is %.1f minutes from the system clock %s; more than %d minutes "
            "means one clock is wrong, so no verdict" % (
                clock["market_clock_utc"], source, skew,
                clock["system_clock_utc"], SKEW_MAX_MINUTES))
    return clock


def load_input(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError as exc:
        raise ScanError("cannot read %s: %s" % (path, exc))
    except ValueError as exc:
        raise ScanError("%s is not valid JSON: %s" % (path, exc))
    data = require_mapping(data, "root")
    for field in ("now_utc", "tickers"):
        if field not in data:
            raise ScanError("root: missing %r" % field)
    system_clock = data.get("system_clock")
    now_utc = parse_ts(data["now_utc"], "now_utc")
    clock = load_market_clock(
        data, now_utc, None if system_clock is None else parse_ts(system_clock, "system_clock"))
    tickers = require_mapping(data["tickers"], "tickers")
    missing = [symbol for symbol in SYMBOLS if symbol not in tickers]
    if missing:
        raise ScanError("tickers: missing %s" % ", ".join(missing))
    entries = data.get("entries_today", {})
    if not isinstance(entries, dict):
        raise ScanError("entries_today: expected an object mapping ticker to a count")
    for ticker, count in entries.items():
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ScanError("entries_today.%s: expected a non-negative integer" % ticker)
    return now_utc, clock, tickers, entries


def run(data_path):
    now_utc, clock, tickers, entries = load_input(data_path)
    is_open, window_note = session_state(now_utc)
    qqq_block = require_mapping(tickers[FILTER], "tickers.%s" % FILTER)
    if "open_0930" not in qqq_block:
        raise ScanError("tickers.%s: missing 'open_0930'" % FILTER)
    qqq = {
        "quote": require_quote(qqq_block.get("quote"), "tickers.%s.quote" % FILTER),
        "open_0930": require_number(qqq_block["open_0930"], "tickers.%s.open_0930" % FILTER),
    }
    if qqq["open_0930"] <= 0:
        raise ScanError("QQQ open_0930 must be positive")
    qqq_age = (now_utc - qqq["quote"]["ts"]).total_seconds()
    if is_open and not -5 <= qqq_age <= QUOTE_MAX_AGE_S:
        raise ScanError("QQQ quote is stale or in the future")
    scan = {
        "now_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "now_et": to_et(now_utc).strftime("%Y-%m-%d %H:%M:%S"),
        "now_sgt": to_sgt(now_utc).strftime("%Y-%m-%d %H:%M:%S"),
        "window_open": is_open,
        "window_note": window_note,
        "results": [],
    }
    scan.update(clock)
    for ticker in MAG7:
        result = scan_ticker(ticker, require_mapping(tickers[ticker], "tickers.%s" % ticker),
                             now_utc, qqq, int(entries.get(ticker, 0)))
        if not is_open:
            result["failed_condition"] = 1
            result["pass"] = False
            result["reason"] = "condition 1: %s" % window_note
            result["side"] = "NONE"
            result["any_pass"] = False
            result["short"]["pass"] = False
            result["short"]["failed_condition"] = 1
            result["short"]["reason"] = "condition 1: %s" % window_note
        scan["results"].append(result)
    return scan


def format_clock(clock):
    text = "market clock %s UTC = %s ET / %s SGT | source %s" % (
        clock["market_clock_utc"], clock["market_clock_et"], clock["market_clock_sgt"],
        clock["market_clock_source"])
    if clock.get("system_clock_utc"):
        text += " | system clock %s | skew %.1f min%s" % (
            clock["system_clock_utc"], clock["skew_minutes"],
            " SKEW FLAG" if clock.get("skew_flag") else "")
    else:
        text += " | system clock not supplied"
    return text


def format_table(scan):
    lines = [
        "scan %s UTC / %s ET / %s SGT — %s" % (
            scan["now_utc"], scan["now_et"], scan["now_sgt"], scan["window_note"]),
        format_clock(scan),
        "%-6s %-6s %-5s %-5s %8s %8s %8s %8s %8s %8s  %s" % (
            "TICK", "SIDE", "COND", "SCOND", "ORH", "ORL", "WIDTH%", "15M", "CHASE%", "QQQ%", "REASON"),
    ]
    for row in scan["results"]:
        def num(value, spec):
            return "-" if value is None else format(value, spec)
        short = row.get("short") or {}
        lines.append("%-6s %-6s %-5s %-5s %8s %8s %8s %8s %8s %8s  %s" % (
            row["ticker"],
            row.get("side", "NONE"),
            row["failed_condition"] if row["failed_condition"] is not None else "-",
            short.get("failed_condition") if short.get("failed_condition") is not None else "-",
            num(row["or_high"], ".2f"),
            num(row["or_low"], ".2f"),
            num(row["or_width_pct"], ".3f"),
            num(row["last_15m_close"], ".2f"),
            num(row["chase_pct"], ".3f"),
            num(row["qqq_pct"], ".3f"),
            row["reason"] or "",
        ))
    passed = [row["ticker"] for row in scan["results"] if row["pass"]]
    short_passed = [row["ticker"] for row in scan["results"] if (row.get("short") or {}).get("pass")]
    lines.append("PASSED: %s" % (",".join(passed) if passed else "none"))
    lines.append("SHORT PASSED: %s" % (",".join(short_passed) if short_passed else "none"))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Mag 7 opening-range scan (read-only)")
    parser.add_argument("--input", help="scan input JSON")
    parser.add_argument("--json", dest="json_out", help="write the full result object here")
    parser.add_argument("--now", help="market clock, ISO-8601 UTC or epoch (never the sandbox clock)")
    parser.add_argument("--now-source", default="unspecified",
                        help="with --now: the tool and field the market clock came from")
    parser.add_argument("--system-clock",
                        help="with --now: the sandbox clock, used only to measure skew")
    parser.add_argument("--system-clock-now", action="store_true",
                        help="with --now: measure skew against this process's own clock, "
                             "so the caller needs no second command")
    parser.add_argument("--window-only", action="store_true",
                        help="print OPEN/CLOSED for --now and exit; fetches no market data")
    args = parser.parse_args(argv)

    try:
        if args.window_only:
            if not args.now:
                raise ScanError("--window-only requires --now, and --now must be the market clock")
            now_utc = parse_ts(args.now, "--now")
            if args.system_clock and args.system_clock_now:
                raise ScanError("--system-clock and --system-clock-now are mutually exclusive")
            if args.system_clock_now:
                system_clock = datetime.now(timezone.utc).replace(microsecond=0)
            else:
                system_clock = None if args.system_clock is None else parse_ts(args.system_clock, "--system-clock")
            clock = load_market_clock({"market_clock_source": args.now_source}, now_utc, system_clock)
            is_open, note = session_state(now_utc)
            print("%s %s" % ("OPEN" if is_open else "CLOSED", note))
            print(format_clock(clock))
            return 0
        if not args.input:
            raise ScanError("--input is required unless --window-only is used")
        scan = run(args.input)
    except ScanError as exc:
        print("SCAN INPUT ERROR: %s" % exc, file=sys.stderr)
        return 2

    print(format_table(scan))
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as handle:
            json.dump(scan, handle, indent=2, sort_keys=True)
            handle.write("\n")
        print("json: %s" % args.json_out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
