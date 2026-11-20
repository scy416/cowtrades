#!/usr/bin/env python3
"""Pick one long option contract for a Mag 7 opening-range break.

Standard library only. No network, no credentials, no order path. It reads one
JSON file, applies the documented filters in a fixed order, and writes one JSON
file. Every contract it looked at is returned with the reason it was kept or
dropped, so a rejection can be read line by line.

    python3 select_option.py --input scan-opt-in.json --json scan-opt-out.json

Exit codes: 0 = ran (whatever the decision), 2 = malformed input (message on
stderr, never a decision).

Decision values:
    TRADE  one contract passed every filter; `chosen` is it
    STOCK  no contract passed; trade the underlying instead, `reason` says why

Input (one object):
{
  "now_utc": "2026-11-20T15:05:00Z",              # required, ISO-8601 with offset
  "underlying": "QQQ",
  "direction": "CALL",                             # CALL = bullish, PUT = bearish
  "stock_last": 620.1,                             # used only if delta must be derived
  "max_premium_usd": 1000,                         # default 1000
  "min_days_to_expiry": 5,                         # default 5, calendar days
  "max_spread_pct": 5.0,                           # default 5.0, of the mid
  "min_open_interest": 500,                        # default 500
  "contracts": [                                   # required
    {"code": "US.QQQ261127C620000", "expiry": "2026-11-27", "type": "CALL",
     "strike": 620, "bid": 6.10, "ask": 6.40, "delta": 0.52,
     "open_interest": 3400, "iv": 0.31, "standard": true,
     "ts": "2026-11-20T15:04:30Z"}
  ]
}

Only `code`, `expiry`, `type`, `strike`, `bid`, `ask` are required per contract.
`delta` is used when present; when absent it is derived from `iv`, `stock_last`,
`strike` and the time to expiry. moomoo reports put deltas as negative, so every
delta comparison in this script is on the magnitude: a put at -0.51 is treated
as 0.51. `iv` may be a decimal (0.31) or a percentage (31.5); a value above 3.0
is read as a percentage. `open_interest` is required for the OI filter;
a contract without it is dropped rather than guessed. `standard` defaults to
true; false is dropped (non-standard contracts are not traded). Missing, invalid,
future or older-than-120-second quote timestamps drop the contract.
"""

import argparse
import datetime as dt
import hashlib
import json
import math
import sys

DEFAULTS = {
    "max_premium_usd": 1000.0,
    "min_days_to_expiry": 5,
    "max_spread_pct": 5.0,
    "min_open_interest": 500,
    "delta_target": 0.50,
    "delta_low": 0.40,
    "delta_high": 0.60,
    "delta_floor": 0.35,
    "max_quote_age_seconds": 120,
    "limit_spread_fraction": 0.25,
    "contract_multiplier": 100,
    "risk_free_rate": 0.0,
}


class OptError(Exception):
    """Malformed input. Exit 2; never a verdict."""


# --- time -----------------------------------------------------------------


def _from_epoch(value, where):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise OptError("%s must be positive and finite, got %r" % (where, value))
    divisor = 1e9 if number >= 1e17 else 1e6 if number >= 1e14 else 1e3 if number >= 1e11 else 1
    seconds = number / divisor
    try:
        return dt.datetime.fromtimestamp(seconds, dt.timezone.utc)
    except (OverflowError, OSError, ValueError):
        raise OptError("%s is out of range: %r" % (where, value))


def parse_ts(value, where):
    if isinstance(value, bool):
        raise OptError("%s is a boolean, not a timestamp" % where)
    if isinstance(value, (int, float)):
        return _from_epoch(value, where)
    if not isinstance(value, str):
        raise OptError("%s must be a string or a number, got %r" % (where, value))
    text = value.strip()
    if not text:
        raise OptError("%s is empty" % where)
    try:
        return _from_epoch(float(text), where)
    except ValueError:
        pass
    iso = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        stamp = dt.datetime.fromisoformat(iso)
    except ValueError:
        raise OptError("%s is not a timestamp: %r" % (where, value))
    if stamp.tzinfo is None:
        raise OptError("%s has no timezone: %r" % (where, value))
    return stamp.astimezone(dt.timezone.utc)


def et_date(stamp):
    # November is EST, UTC-5. The competition window is all in November.
    return (stamp - dt.timedelta(hours=5)).date()


# --- numbers --------------------------------------------------------------


def num(value, where):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OptError("%s must be a number, got %r" % (where, value))
    if math.isnan(value) or math.isinf(value):
        raise OptError("%s must be finite, got %r" % (where, value))
    return float(value)


def opt_num(value):
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (int, float)):
        return None
    number = float(value)
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def norm_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_delta(kind, spot, strike, iv, days, rate):
    if spot <= 0 or strike <= 0 or iv <= 0 or days <= 0:
        return None
    t = days / 365.0
    vol = iv * math.sqrt(t)
    d1 = (math.log(spot / strike) + (rate + 0.5 * iv * iv) * t) / vol
    if kind == "CALL":
        return norm_cdf(d1)
    return norm_cdf(d1) - 1.0


def money(x):
    return round(x + 0.0, 4)


def report_row(c, verdict, note, mid=None, spread_pct=None, delta=None, delta_source=None,
               limit=None, premium=None):
    """One auditable line per contract. Plain JSON types only."""
    return {
        "code": c["code"],
        "type": c["type"],
        "strike": c["strike"],
        "expiry": c["expiry_text"],
        "bid": c["bid"],
        "ask": c["ask"],
        "mid": None if mid is None else round(mid, 4),
        "spread_pct": None if spread_pct is None else round(spread_pct, 3),
        "delta": None if delta is None else round(delta, 4),
        "delta_source": delta_source,
        "open_interest": c["open_interest"],
        "limit": limit,
        "premium": premium,
        "verdict": verdict,
        "note": note,
    }


# --- selection ------------------------------------------------------------


def load_input(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except FileNotFoundError:
        raise OptError("input file not found: %s" % path)
    except json.JSONDecodeError as exc:
        raise OptError("input is not valid JSON: %s" % exc)
    if not isinstance(payload, dict):
        raise OptError("input must be a JSON object")

    now = parse_ts(payload.get("now_utc"), "now_utc")
    direction = str(payload.get("direction", "")).upper()
    if direction not in ("CALL", "PUT"):
        raise OptError("direction must be CALL or PUT, got %r" % payload.get("direction"))

    rows = payload.get("contracts")
    if not isinstance(rows, list):
        raise OptError("contracts must be a list")
    if not rows:
        raise OptError("contracts is empty")

    settings = dict(DEFAULTS)
    for key in DEFAULTS:
        if key in payload and payload[key] is not None:
            settings[key] = num(payload[key], key)
    settings["min_days_to_expiry"] = int(settings["min_days_to_expiry"])

    contracts = []
    for index, row in enumerate(rows):
        where = "contracts[%d]" % index
        if not isinstance(row, dict):
            raise OptError("%s must be an object" % where)
        code = row.get("code")
        if not isinstance(code, str) or not code:
            raise OptError("%s.code is required" % where)
        expiry_text = row.get("expiry")
        if not isinstance(expiry_text, str) or not expiry_text:
            raise OptError("%s.expiry is required" % where)
        try:
            expiry = dt.date.fromisoformat(expiry_text[:10])
        except ValueError:
            raise OptError("%s.expiry is not a date: %r" % (where, expiry_text))
        kind = str(row.get("type", "")).upper()
        if kind not in ("CALL", "PUT"):
            raise OptError("%s.type must be CALL or PUT" % where)
        strike = num(row.get("strike"), where + ".strike")
        bid = num(row.get("bid"), where + ".bid")
        ask = num(row.get("ask"), where + ".ask")
        contracts.append(
            {
                "code": code,
                "expiry": expiry,
                "expiry_text": expiry.isoformat(),
                "type": kind,
                "strike": strike,
                "bid": bid,
                "ask": ask,
                "delta": opt_num(row.get("delta")),
                "open_interest": opt_num(row.get("open_interest")),
                "iv": opt_num(row.get("iv")),
                "standard": row.get("standard", True) is not False,
                "ts": row.get("ts"),
            }
        )

    return {
        "now": now,
        "direction": direction,
        "underlying": str(payload.get("underlying", "")),
        "stock_last": opt_num(payload.get("stock_last")),
        "settings": settings,
        "contracts": contracts,
    }


def evaluate(job):
    now = job["now"]
    settings = job["settings"]
    today = et_date(now)
    direction = job["direction"]
    notes = []

    wanted = [c for c in job["contracts"] if c["type"] == direction]
    if not wanted:
        return {
            "decision": "STOCK",
            "reason": "no %s contracts in the chain snapshot" % direction,
            "expiry": None,
            "chosen": None,
            "contracts": [],
        }

    eligible_expiry = sorted({c["expiry"] for c in wanted if (c["expiry"] - today).days >= settings["min_days_to_expiry"]})
    if not eligible_expiry:
        closest = min((c["expiry"] - today).days for c in wanted)
        return {
            "decision": "STOCK",
            "reason": "nearest %s expiry is %d calendar days out, under the %d-day minimum"
            % (direction, closest, settings["min_days_to_expiry"]),
            "expiry": None,
            "chosen": None,
            "contracts": [],
        }
    expiry = eligible_expiry[0]
    days = (expiry - today).days

    rows = []
    priced = []
    for c in wanted:
        if c["expiry"] != expiry:
            rows.append(report_row(c, "other_expiry",
                                   "expiry %s is not the chosen %s" % (c["expiry_text"], expiry.isoformat())))
            continue
        note = []
        keep = True
        if not c["standard"]:
            keep = False
            note.append("non-standard contract")
        quote_age = None
        if c["ts"] is None:
            keep = False
            note.append("quote timestamp missing")
        else:
            try:
                quote_age = (now - parse_ts(c["ts"], "contract ts")).total_seconds()
            except OptError:
                keep = False
                note.append("quote timestamp unreadable")
        if quote_age is not None and quote_age < 0:
            keep = False
            note.append("quote timestamp is in the future")
        if quote_age is not None and quote_age > settings["max_quote_age_seconds"]:
            keep = False
            note.append("quote is %.0f s old" % quote_age)
        if c["bid"] <= 0 or c["ask"] <= 0:
            keep = False
            note.append("no two-sided quote (bid %.2f ask %.2f)" % (c["bid"], c["ask"]))
        if c["ask"] < c["bid"]:
            keep = False
            note.append("ask below bid")
        if c["open_interest"] is None:
            keep = False
            note.append("open interest missing")
        elif c["open_interest"] < settings["min_open_interest"]:
            keep = False
            note.append("open interest %.0f under %d" % (c["open_interest"], settings["min_open_interest"]))

        mid = (c["bid"] + c["ask"]) / 2.0 if c["bid"] > 0 and c["ask"] > 0 else None
        spread = c["ask"] - c["bid"] if mid is not None else None
        spread_pct = (100.0 * spread / mid) if mid and spread is not None else None
        if spread_pct is not None and spread_pct > settings["max_spread_pct"]:
            keep = False
            note.append("spread %.2f%% of mid over %.2f%%" % (spread_pct, settings["max_spread_pct"]))

        delta = c["delta"]
        delta_source = "chain"
        if delta is None:
            iv = c["iv"]
            if iv is not None and iv > 3.0:
                iv = iv / 100.0                      # moomoo sends 31.5, not 0.315
            if iv is not None and job["stock_last"]:
                delta = bs_delta(c["type"], job["stock_last"], c["strike"], iv, days, settings["risk_free_rate"])
                delta_source = "derived"
            if delta is None:
                keep = False
                note.append("delta missing and cannot be derived")

        limit = None
        premium = None
        if mid is not None and spread is not None and mid > 0:
            limit = money(mid + settings["limit_spread_fraction"] * spread)
            premium = money(limit * settings["contract_multiplier"])

        row = report_row(c, "kept" if keep else "dropped", "; ".join(note), mid=mid,
                         spread_pct=spread_pct, delta=delta, delta_source=delta_source,
                         limit=limit, premium=premium)
        rows.append(row)
        if keep:
            priced.append(row)

    if not priced:
        dropped = [r["note"] for r in rows if r["verdict"] == "dropped" and r["note"]]
        detail = "; ".join(sorted(set(dropped))[:3])
        return {
            "decision": "STOCK",
            "reason": "no %s contract at expiry %s passed the filters%s"
            % (direction, expiry.isoformat(), (": " + detail) if detail else ""),
            "expiry": expiry.isoformat(),
            "days_to_expiry": days,
            "chosen": None,
            "contracts": rows,
        }

    band = [r for r in priced if settings["delta_low"] <= abs(r["delta"]) <= settings["delta_high"]]
    if band:
        band.sort(key=lambda r: (abs(abs(r["delta"]) - settings["delta_target"]), r["premium"], r["strike"]))
        primary = band[0]
    else:
        primary = None
        notes.append("no contract inside delta %.2f-%.2f" % (settings["delta_low"], settings["delta_high"]))

    chosen = None
    if primary is not None and primary["premium"] <= settings["max_premium_usd"]:
        chosen = primary
        notes.append("delta %.3f is closest to %.2f" % (primary["delta"], settings["delta_target"]))
    elif primary is not None:
        notes.append("delta %.3f costs $%.2f, over the $%.2f cap" % (primary["delta"], primary["premium"], settings["max_premium_usd"]))
        # Step one strike out at a time: same expiry, same type, delta magnitude
        # falling away from the target, never under the floor.
        outward = [
            r for r in priced
            if r is not primary
            and settings["delta_floor"] <= abs(r["delta"]) < abs(primary["delta"])
            and r["premium"] <= settings["max_premium_usd"]
        ]
        outward.sort(key=lambda r: (-abs(r["delta"]), r["premium"]))
        if outward:
            chosen = outward[0]
            notes.append("stepped out to strike %.2f, delta %.3f, $%.2f" % (chosen["strike"], chosen["delta"], chosen["premium"]))

    if chosen is None:
        return {
            "decision": "STOCK",
            "reason": "; ".join(notes) or "no contract met the delta and premium rules",
            "expiry": expiry.isoformat(),
            "days_to_expiry": days,
            "chosen": None,
            "contracts": rows,
        }

    return {
        "decision": "TRADE",
        "reason": "; ".join(notes),
        "expiry": expiry.isoformat(),
        "days_to_expiry": days,
        "chosen": {
            "code": chosen["code"],
            "type": chosen["type"],
            "strike": chosen["strike"],
            "expiry": expiry.isoformat(),
            "bid": chosen["bid"],
            "ask": chosen["ask"],
            "mid": chosen["mid"],
            "spread_pct": round(chosen["spread_pct"], 3),
            "delta": round(chosen["delta"], 4),
            "delta_source": chosen["delta_source"],
            "open_interest": chosen["open_interest"],
            "limit": chosen["limit"],
            "premium": chosen["premium"],
        },
        "contracts": rows,
    }


def script_sha(path):
    try:
        with open(path, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()[:16]
    except OSError:
        return None


def main(argv):
    parser = argparse.ArgumentParser(description="Select one long option contract.")
    parser.add_argument("--input", required=True)
    parser.add_argument("--json", dest="out", required=True)
    parser.add_argument("--self-hash", action="store_true", help="print this file's sha256 prefix and exit")
    args = parser.parse_args(argv)

    if args.self_hash:
        print(script_sha(__file__))
        return 0

    try:
        job = load_input(args.input)
        result = evaluate(job)
    except OptError as exc:
        sys.stderr.write("select_option: %s\n" % exc)
        return 2

    result["underlying"] = job["underlying"]
    result["direction"] = job["direction"]
    result["now_utc"] = job["now"].strftime("%Y-%m-%dT%H:%M:%SZ")
    result["now_et"] = et_date(job["now"]).isoformat()
    result["script_sha"] = script_sha(__file__)
    result["contracts_considered"] = len(job["contracts"])

    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=1, sort_keys=True)
        handle.write("\n")

    if result["decision"] == "TRADE":
        c = result["chosen"]
        print("%s %s %s %s strike %.2f delta %.3f limit %.2f premium %.2f expiry %s" % (
            result["underlying"], result["direction"], result["decision"], c["code"],
            c["strike"], c["delta"], c["limit"], c["premium"], c["expiry"]))
    else:
        print("%s %s %s: %s" % (result["underlying"], result["direction"], result["decision"], result["reason"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
