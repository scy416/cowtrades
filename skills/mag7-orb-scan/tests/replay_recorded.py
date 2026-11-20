import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from broker_data import history_bars, quotes
from phase1 import scan
from risk import RiskError, fresh_quote, timestamp
from runtime import Runtime
from replay_broker import ReplayBroker
from run_runtime_tests import broker, bundle


FIXTURE = Path(__file__).parent / "fixtures" / "recorded-20261119-20.json"


def replay():
    content = FIXTURE.read_bytes()
    recorded = json.loads(content)
    aapl, qqq, five = [], [], []
    for call in recorded["calls"]:
        if call["tool"] != "quote_history_kline":
            continue
        minutes = 5 if call["arguments"]["ktype"] == 6 else 15
        bars = history_bars(call["result"], minutes, call["observed_at"])
        if minutes == 5:
            five.extend(bars)
        elif call["arguments"]["symbol"] == "US.AAPL":
            aapl.extend(bars)
        elif call["arguments"]["symbol"] == "US.QQQ":
            qqq.extend(bars)
    aapl.sort(key=lambda b: b["end"])
    five.sort(key=lambda b: b["end"])
    low = min(b["low"] for b in aapl if b["end"].startswith("2026-11-18"))
    historical = []
    for bar in aapl:
        now = bar["end"]
        if not now.startswith("2026-11-19") or not "15:15" <= now[11:16] < "20:00":
            continue
        qbar = next(b for b in qqq if b["end"] == now)
        def assumed_quote(price):
            return {"bid": round(price - 0.01, 6), "ask": round(price + 0.01, 6), "last": price, "ts": now}
        raw = {"now_utc": now, "tickers": {
            "AAPL": {"quote": assumed_quote(bar["close"]),
                     "bars_15m": [b for b in aapl if b["end"] <= now],
                     "bars_5m": [b for b in five if b["end"] <= now],
                     "prior_day_low": low, "stock_tick_size": 0.01, "entries_today": 0,
                     "events": {"checked_at": now, "sources": ["REPLAY_ASSUMPTION_NOT_HISTORICAL_NEWS"],
                                "earnings_clear": True, "calendar_checked": True,
                                "scheduled_event": False, "headline": "neutral"}},
            "QQQ": {"quote": assumed_quote(qbar["close"]), "bars_15m": [b for b in qqq if b["end"] <= now]}}}
        rows = scan(raw)
        replay_broker = ReplayBroker(now)
        output = Runtime(replay_broker, False).run(lambda: {
            "scanner_input": raw, "option_inputs": {}, "text": "\n".join(json.dumps(row) for row in rows)})
        historical.append({"cycle_id": now, "aapl": rows[0], "runtime": output,
                           "captured_orders": replay_broker.captured})

    snapshot = next(c for c in recorded["calls"] if c["tool"] == "quote_market_snapshot")
    option_quotes = []
    for symbol, quote in quotes(snapshot["result"]).items():
        if symbol == "US.AAPL":
            continue
        spread = (quote["ask"] - quote["bid"]) / ((quote["ask"] + quote["bid"]) / 2)
        try:
            fresh_quote(quote, snapshot["observed_at"])
            freshness = "fresh"
        except RiskError as error:
            freshness = str(error)
        option_quotes.append({"symbol": symbol, "quote": quote, "observed_at": snapshot["observed_at"],
                              "age_seconds": (timestamp(snapshot["observed_at"]) - timestamp(quote["ts"])).total_seconds(),
                              "freshness": freshness, "spread_fraction": spread,
                              "liquidity_pass": spread <= 0.05, "category": "EXPECTED_PREMARKET_STALENESS"})

    sim = broker()
    phases = [{"phase": "entry_and_take_profit", "result": Runtime(sim, False).run(lambda: bundle())}]
    symbol = sim.orders[0]["symbol"]
    fill = sim.orders[0]["fill_price"]
    for minute, gain in ((30, 0.10), (45, 0.20)):
        bid = round(fill * (1 + gain), 6)
        sim.set_quote(symbol, bid, bid + 0.04, f"2026-11-20T15:{minute}:00Z", bid + 0.02)
        phases.append({"phase": f"ratchet_plus_{int(gain * 100)}pct", "result": Runtime(sim, False).run()})
    sim.set_quote(symbol, fill * 1.14, fill * 1.14 + 0.04, "2026-11-20T16:00:00Z")
    phases.append({"phase": "stop_cancel_confirm_exit", "result": Runtime(sim, False).run()})
    final = sim.snapshot()
    return {"mode": "OFFLINE_CAPTURE_ONLY", "broker_mutations_sent": 0,
            "fixture_sha256": hashlib.sha256(content).hexdigest(), "source_session": recorded["session_id"],
            "assumptions": [
                "Historical OHLCV and turnover are unchanged recorded MCP values; no look-ahead bars are passed to Scout.",
                "Historical bid/ask were not captured: quote proxy is candle close +/- $0.01, tick $0.01; these are assumptions, not executable-price history.",
                "Historical news was not collected: neutral event clearance is an explicit test assumption, not a factual earnings/news assertion.",
                "Only AAPL and QQQ histories were captured. Missing other tickers remain ERROR and the seven-symbol audit refuses entries.",
                "Recorded option snapshots keep their Nov20 premarket timestamps and spreads; they are not transplanted into Nov19.",
                "The separate complete lifecycle uses synthetic scanner/option fixtures, simulated fills and a $100,000 simulator account; it is not a historical fill or broker acceptance test.",
                "Synthetic entries assume an immediate fill at min(limit, ask), including below-ask limits; this is not an order-book matching model. Exits fill at bid when marketable, with zero fees. Cancellation is instant unless a focused test injects a race.",
                "MCP request objects are captured only. No transport, production response mapping or cloud account-wide serializer is exercised."],
            "historical_cycles": historical, "recorded_option_quotes": option_quotes,
            "synthetic_lifecycle": {"phases": phases, "captured_requests": sim.captured,
                                    "orders": sim.orders, "final_positions": final["positions"],
                                    "simulated_realized_pnl": final["today_realized"]}}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    result = replay()
    Path(args.output).write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    lifecycle = result["synthetic_lifecycle"]
    for phase in lifecycle["phases"]:
        for event in phase["result"]["events"]:
            if event["action"] in ("FIRST_FILL_PROTECTED", "MANAGED", "CANCEL_CONFIRMED", "EXIT"):
                print(json.dumps({"phase": phase["phase"], **event}, allow_nan=False))
    print(json.dumps({"historical_cycles": len(result["historical_cycles"]),
                      "historical_aapl_entries": sum(c["aapl"]["side"] != "HOLD" for c in result["historical_cycles"]),
                      "captured_requests": len(lifecycle["captured_requests"]),
                      "final_positions": lifecycle["final_positions"], "broker_mutations_sent": 0}))


if __name__ == "__main__":
    main()
