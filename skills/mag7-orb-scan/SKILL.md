---
name: mag7-orb-scan
description: Read-only opening-range breakout scan for the Magnificent 7 (AAPL, MSFT, GOOGL, AMZN, NVDA, META, TSLA) with a QQQ market filter. Computes the 09:30-10:00 ET opening range, tests for a 15-minute close above it, applies the chase and event filters, and emits one evidence-stamped proposal object per ticker. Proposes only; never places, modifies or cancels an order.
allowed-tools: Read
metadata:
  version: 1.0.0
  requires:
    mcp_servers:
      - moomoo
---

# Mag 7 opening-range scan

Use this skill to turn market data into one explainable BUY-or-HOLD proposal per Mag 7 ticker.
It is a **proposal** skill. It has no order capability and must never be given one.

## Universe

Trade only AAPL, MSFT, GOOGL, AMZN, NVDA, META, TSLA. QQQ is a filter input and is never traded.

## Definitions

| Term | Definition |
| --- | --- |
| Opening range (OR) | The high and low of the session between 09:30 and 10:00 ET. `ORH` = high, `ORL` = low. |
| OR width | `(ORH - ORL) / ORH`. Accept only 0.4% to 2.5%. Narrower is noise; wider puts the stop too far away. |
| Breakout | A **closed** 15-minute candle with a close strictly above `ORH`. An unclosed candle never counts. |
| Chase guard | Last price no more than 1.0% above `ORH`. Above that, pass. |
| QQQ filter | QQQ last price above its 09:30 ET opening price. |
| Event filter | No earnings for the ticker before tomorrow's open, and no breaking headline that is a major negative (lawsuit, guidance cut, regulator action). |

## Entry window

10:00-15:00 ET on a normal day. Fri Nov 27, 2026 is a half day: 10:00-12:00 ET. Thu Nov 26, 2026 is
closed. No pre-market or after-hours evaluation. SGT = ET + 13h.

## Procedure

1. **Window check.** Outside an entry window, emit HOLD for all seven tickers with the reason
   `outside entry window` and stop. Do not fetch quotes.
2. **Market filter.** Read QQQ last and its 09:30 ET open, with timestamps. Record both.
3. **Per ticker**, read and keep the source values:
   - quote: bid, ask, last, quote timestamp
   - today's 1-minute bars and 15-minute bars, with retrieval time
   - the 09:30-10:00 ET bars that define `ORH` and `ORL`
   - recent headlines for the ticker
4. **Compute** `ORH`, `ORL`, `or_width_pct`, `price_above_orh_pct`, and the latest closed 15-minute close.
5. **Test** every condition. Evaluate in order and report the first failure:
   1. inside an entry window
   2. a 15-minute candle closed above `ORH`
   3. `0.4% <= or_width_pct <= 2.5%`
   4. `price_above_orh_pct <= 1.0%`
   5. QQQ above its 09:30 open
   6. event filter passes
   7. first entry in that ticker today
6. **Emit** exactly one JSON Lines object per ticker, in the format below.

## Data integrity

- A quote older than 2 minutes is stale. A missing, stale or ambiguous input, or a failed data call,
  means HOLD for that ticker with the reason naming the missing input.
- Never estimate, interpolate or remember a price, an opening-range level, an earnings date or a headline.
- Stamp every value you use. If you cannot stamp it, you cannot use it.
- Never claim you queried a source you did not call.

## Output — one JSON object per line, seven lines

```json
{"cycle_id":"<ISO-8601 UTC>","agent":"Scout","ticker":"AAPL","side":"BUY|HOLD","limit_price":null,"stop_price":null,"target_price":null,"or_high":null,"or_low":null,"or_width_pct":null,"price_above_orh_pct":null,"qqq_check":{"pass":false,"price":null,"open_0930":null,"ts":"<ts>"},"earnings_check":{"pass":false,"detail":"<text>","ts":"<ts>"},"headline_check":{"pass":false,"detail":"<text>","ts":"<ts>"},"quote_ts":"<ts>","bars_ts":"<ts>","reason":"<text>"}
```

- Same `cycle_id` on all seven lines.
- HOLD keeps every numeric trade field `null` and puts the failed condition or missing input in `reason`.
- BUY fills: `limit_price` = ask x 1.0005, `stop_price` = max(`ORL`, entry x 0.985),
  `target_price` = entry + 2 x (entry - stop).

This skill never sizes positions, never checks account equity and never touches an order. Sizing and
rule enforcement belong to the agent that executes, not to the scanner.
