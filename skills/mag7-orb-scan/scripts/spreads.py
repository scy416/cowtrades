"""Bull call debit spreads: only when IV is rich; buy the long leg first, close the short leg first.

Selection is deterministic and uses only the chain the caller passes in. Execution is NOT wired:
a spread goes live only if the 2026-11-23 paper test on acc 5829927 proves both legs and their order.
"""

import json
from risk import RiskError, count, number, timestamp
from scan import MAG7

IV_RICH = 0.7
MIN_DAYS = 5
LONG_DELTA = (0.45, 0.60)
SHORT_DELTA = (0.25, 0.35)
MIN_OPEN_INTEREST = 500
MAX_SPREAD = 0.05
MAX_DEBIT = 5000


def iv_gate(job):
    pct = number(job.get("iv_percentile"), "iv_percentile", 0)
    if pct > 1:
        raise RiskError("iv_percentile must be a 0-1 fraction")
    return pct >= IV_RICH


def contract(row, side):
    if not isinstance(row, dict):
        raise RiskError("chain row is not an object")
    if row.get("type") != "CALL" or row.get("multiplier") != 100:
        raise RiskError("only standard 100x calls")
    code = row.get("code")
    if not isinstance(code, str) or not code.startswith("US.") or code[3:6] == "QQQ":
        raise RiskError("invalid option code")
    strike = number(row.get("strike"), "strike", 0.000001)
    bid = number(row.get("bid"), "bid", 0)
    ask = number(row.get("ask"), "ask", 0)
    delta = number(row.get("delta"), "delta", -1)
    if not 0 < bid < ask:
        raise RiskError("chain quote is not two sided")
    if ask - bid > MAX_SPREAD * ask + 1e-9:
        raise RiskError("chain spread too wide")
    if count(row.get("open_interest"), "open_interest") < MIN_OPEN_INTEREST:
        raise RiskError("open interest below floor")
    if not 0 < delta <= 1:
        raise RiskError("call delta out of range")
    return {"code": code, "type": "CALL", "strike": strike, "expiry": row.get("expiry"), "bid": bid, "ask": ask,
            "delta": delta, "multiplier": 100, "ts": timestamp(row.get("ts")).isoformat(), "role": side}


def pick(rows, band, target):
    inside = [r for r in rows if band[0] <= r["delta"] <= band[1]]
    if not inside:
        return None
    return min(inside, key=lambda r: (abs(r["delta"] - target), r["code"]))


def select(job):
    if job.get("ticker") not in MAG7:
        raise RiskError("spread underlying outside Mag 7")
    if not iv_gate(job):
        return {"action": "NO_SPREAD", "reason": "implied volatility is not rich"}
    rows = job.get("chain")
    if not isinstance(rows, list) or not rows:
        raise RiskError("option chain unavailable")
    candidates = [contract(row, "LONG") for row in rows]
    expiry = job.get("expiry")
    if expiry is not None:
        candidates = [r for r in candidates if r["expiry"] == expiry]
    days = count(job.get("expiry_days"), "expiry_days")
    if days < MIN_DAYS:
        return {"action": "NO_SPREAD", "reason": "expiry inside the five-day floor"}
    long_leg = pick([{**r, "role": "LONG"} for r in candidates], LONG_DELTA, 0.50)
    if long_leg is None:
        return {"action": "NO_SPREAD", "reason": "no call inside the long delta band"}
    higher = [r for r in candidates if r["strike"] > long_leg["strike"] and r["expiry"] == long_leg["expiry"]]
    short_leg = pick([{**r, "role": "SHORT"} for r in higher], SHORT_DELTA, 0.30)
    if short_leg is None:
        return {"action": "NO_SPREAD", "reason": "no higher strike inside the short delta band"}
    debit = long_leg["ask"] - short_leg["bid"]
    if debit <= 0:
        return {"action": "NO_SPREAD", "reason": "net debit is not positive"}
    equity = number(job.get("net_assets"), "net_assets", 0.000001)
    cap = min(MAX_DEBIT, 0.05 * equity)
    premium = debit * 100
    if premium > cap:
        return {"action": "NO_SPREAD", "reason": "spread debit above the premium cap"}
    width = short_leg["strike"] - long_leg["strike"]
    return {"action": "SPREAD", "ticker": job["ticker"], "expiry": long_leg["expiry"], "expiry_days": days,
            "long": long_leg, "short": short_leg, "debit": round(debit, 4), "premium": round(premium, 2),
            "width": round(width, 4), "max_gain": round((width - debit) * 100, 2), "max_loss": round(premium, 2),
            "contracts": 1,
            "legs": legs(long_leg, short_leg)}


def legs(long_leg, short_leg):
    return {"open": [{"action": "BUY", "code": long_leg["code"], "quantity": 1, "price": long_leg["ask"]},
                     {"action": "SELL", "code": short_leg["code"], "quantity": 1, "price": short_leg["bid"]}],
            "close": [{"action": "BUY", "code": short_leg["code"], "quantity": 1, "price": short_leg["ask"]},
                      {"action": "SELL", "code": long_leg["code"], "quantity": 1, "price": long_leg["bid"]}]}


def legal(sequence):
    codes = [step["code"] for step in sequence]
    if len(sequence) != 2 or len(set(codes)) != 2:
        raise RiskError("a spread is exactly two legs, long first on open and short first on close")
    return True


def main(argv=None):
    import argparse
    import sys
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    try:
        with open(args.input, encoding="utf-8") as handle:
            job = json.load(handle)
        result = select(job)
        text = json.dumps(result, allow_nan=False, separators=(",", ":"))
        if args.output:
            with open(args.output, "w", encoding="utf-8") as handle:
                handle.write(text + "\n")
        print(text)
        return 0
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(json.dumps({"action": "ERROR", "reason": str(error)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
