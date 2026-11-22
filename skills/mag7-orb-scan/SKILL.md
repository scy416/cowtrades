---
name: mag7-orb-scan
description: Deterministic Mag 7 bullish Phase 1 candidate calculations and no-order verification. Compute TREND/SCALP entries, call selection with IV stress, sizing, software exits, reconciliation decisions and exact proposal audits. Use only with explicitly configured candidate agents; this package does not place orders or constitute a production release.
allowed-tools: Bash, Read, Write
metadata:
  version: 3.1.0-candidate
---

# Mag 7 Phase 1 candidate

## Release boundary

Treat this package as a candidate, not a completed execution system. Do not deploy or trade merely because its tests pass. Production remains on its existing pinned package until the owner-authorized release gates pass. Keep the existing production control and TEST flags unchanged during isolated tests.

Use only Mag 7 long stocks, long calls and the stock SHORT mirror. Never propose QQQ, PUT, spreads or hedges. Native stops are opt-in per instrument (`Runtime(native_stops=True)`) and stay off for an instrument until its paper test passes. `scan.py` and `select_option.py` remain as legacy regression references, not candidate entry points. The supplied adapters never call a network, credential service or durable store. `Runtime` can submit/cancel through an injected broker port, but only the in-memory `ReplayBroker` implements that port here; do not treat it as a production transport.

## Commands

Find this pinned package with Glob; substitute the actual path below. Run Python only for these scripts/tests. Do not calculate prices, timestamps, percentages, indicators, quantities or risk thresholds in prose.

```sh
python3 scripts/phase1.py window --now <market_timestamp>
python3 scripts/phase1.py scan --input scan-input.json --output proposals.jsonl
python3 scripts/phase1.py select --input option-input.json --output option-output.json
python3 scripts/phase1.py audit --input audit-input.json --output audit-output.json
python3 scripts/risk.py gate --input account-input.json
python3 scripts/risk.py size --input size-input.json
python3 scripts/risk.py manage --input management-input.json
python3 scripts/risk.py reconcile --input reconcile-input.json
python3 tests/run_scan_tests.py
python3 tests/run_option_tests.py
python3 tests/run_phase1_tests.py
python3 tests/run_risk_tests.py
python3 tests/run_lifecycle_tests.py
python3 tests/run_runtime_tests.py
python3 tests/run_broker_data_tests.py
python3 tests/run_replay_tests.py
python3 tests/replay_recorded.py --output replay-result.json
```

Run focused tests during development; run the full suite only immediately before a release cutover. The replay command captures requests without sending them. Keep its recorded-data results separate from its explicitly synthetic lifecycle.

Use returned JSON literally. Exit 2 or any row with `status: ERROR` means an error must reach Guard, never quiet. Valid data carries `status: OK`; an intentionally closed entry window carries `status: CLOSED`. A script exit 0 alone is not a passing trading verdict. Ordinary input/output files are temporary transport, never restart state. Do not use `risk.py validate` with model-authored expected rows; use `phase1.py audit`, which recomputes expected rows from raw input.

## Market data contract

Obtain data only from bound read-only moomoo tools. Copy raw numbers and timestamps without reinterpretation. Use `quote_market_snapshot` for quotes; historical klines supply `open`, `high`, `low`, `close`, `time_key`, `volume`, `turnover`. Map those literal fields to the contract below; do not substitute `last_close` or a previous-session `last_price` for current RTH evidence.

Runtime probe verified `quote_history_kline`: `symbol`, date `start`/`end`, `ktype`, `autype`, `num` up to 370, `extended_time`. `ktype=7` is 15m, `6` is 5m, `2` is daily; `autype=1` forward-adjusted; `extended_time=0` RTH. The observed `end` is exclusive despite schema wording. A returned `next_time` is not accepted by the registered schema; request bounded date windows and verify completeness instead of inventing a cursor parameter. Use at least ten completed November EST sessions for same-time volume, 100 closed 5m bars for RSI and 21 adjusted daily closes for RV20.

Historical turnover is unadjusted USD while older OHLC can be dividend-adjusted: never derive historical adjusted prices from turnover. Current-session VWAP uses actual turnover divided by share volume; the scanner checks their consistency against current bars. Intraday timestamps are bar ends. Future bars are dropped regardless of a caller's `closed` flag. Current-session gaps and duplicate timestamps block the ticker.

Quote timestamps accept epoch seconds/milliseconds/microseconds/nanoseconds, numeric strings or offset ISO. Naive timestamps are invalid. Historical intraday data must be from the competition's November EST lookback; the legacy timezone helper is not a general DST converter. Request and validate current RTH evidence; premarket snapshots can carry fresh bid/ask alongside the previous RTH last price.

Scanner input:

```json
{
  "now_utc": "<market timestamp>",
  "tickers": {
    "AAPL": {
      "quote": {"last": 0, "bid": 0, "ask": 0, "ts": "<quote timestamp>"},
      "bars_15m": [{"end":"<bar end>","open":0,"high":0,"low":0,"close":0,"volume":0,"turnover":0}],
      "bars_5m": [{"end":"<bar end>","open":0,"high":0,"low":0,"close":0,"volume":0,"turnover":0}],
      "prior_day_low": 0,
      "stock_tick_size": 0.01,
      "entries_today": 0,
      "events": {"checked_at":"<timestamp>","sources":["<actual evidence reference>"],"earnings_clear":true,"calendar_checked":true,"scheduled_event":false,"headline":"neutral"}
    },
    "QQQ": {"quote":{"last":0,"bid":0,"ask":0,"ts":"<timestamp>"},"bars_15m":[]}
  }
}
```

Repeat the stock structure for all seven tickers. The zero prices above are placeholders and will fail validation. Derive `entries_today` from complete broker filled-entry history, never an absent local ticket file. Do not assume zero if broker history is unavailable. Headlines/earnings/calendar fields are source-backed judgments, not invented facts. The scanner outputs seven JSON Lines with code-derived rationale and assertions, never directional shorts or puts.

TREND requires rising VWAP, at least +0.5 percentage-point relative strength versus QQQ, and volume breakout or a held pullback. SCALP requires the stretch, RSI, support and closed reversal together. Weak QQQ reduces TREND size rather than vetoing it. Entry window ends exclusively at 15:00 ET (12:00 on November 27); the independent flatten is later. A closed-window test is not proof of an in-window live entry.

## Option selection

Pass a code-generated BUY proposal, market `now_utc`, `planned_exit_days`, ordered `adjusted_daily_closes`, current `spot`, explicit `risk_free_rate`, `round_trip_cost_per_share`, and `contracts`.

Each contract requires `code`, `underlying`, `type: CALL`, `expiry` ISO date, `strike`, positive `bid`/`ask`, `ts`, chain `delta`, `open_interest`, `standard: true`, `multiplier: 100`, `iv`, `iv_unit: decimal|percent`, and `tick_size`. Never invent tick metadata; the probe did not expose it. Contract code must match underlying, expiry and strike. Negative put delta is not a call delta. An invalid/missing IV is reported separately from liquidity.

TREND delta 0.45–0.65, 7–21 DTE, not this week; SCALP 0.60–0.75, 7–14 DTE and at most a 30-minute horizon. Spread at most 5% of mid, OI at least 500, quote age 0–120 seconds. Compute RV10/RV20, expected expiry and planned-horizon moves separately. Use remaining-time Black–Scholes repricing with an IV-drop scenario and explicit cost allowance; this European, no-dividend approximation is not an executable option valuation or profit forecast. Reject if planned breakeven consumes more than 70% of the planned-horizon expected move.

Rich IV (>1.2 times mean RV) or a scheduled event sets the smaller-call sizing flag. Never build a spread. The selector returns an explicit stock proposal if no call qualifies; Guard must not independently switch instruments after receiving a CALL. No quantity is authorised by selection; run sizing separately.

## Account and sizing contract

`risk.py gate` requires `now_utc`, `net_assets`, `today_realized`, `unrealized`, `orders_today`, `position_count`, `pending_entry_count`, and boolean `kill`. Counts must be nonnegative integers. Null P&L is not zero. With no stored day-start value, compute net assets minus today's realised P&L minus current unrealised P&L. The caller must establish both P&L inputs from complete actual fills/positions. A verified empty fill history plus empty positions supports arithmetic zero; null cash fields alone do not.

Entry rules: daily loss at least 8%, NAV below $75,000, six current/pending positions, manual kill or insufficient exit-order reserve block entries. Keep management active. Missing day P&L also blocks entries but does not suppress a detected floor flatten. Reserve at least 40 orders, enlarged for the possible exit workload, while remaining strictly below 200.

`risk.py size` adds `ticker`, `instrument: STOCK|CALL`, `setup_family: TREND|SCALP`, `entries_today`, `entry`, `cash_available`, `name_exposure`, `qqq_weak`; CALL also needs `iv_rich_or_event` and `open_pending_premium`, STOCK needs `initial_stop`. Use cash, not margin buying power. Respect the broker's current maximum quantity independently; never round up. Verify the competition's exposure definition before treating a position valuation as `name_exposure`.

## Restart reconstruction and exits

The owner authorised approximate broker reconstruction on November 20. Memory Store ordinary writes/readbacks passed across independent sessions and children; REST stale-hash writes returned 409. Runtime Write/Edit do not accept `content_sha256`, so the conditional runtime gate did not pass. Do not mount/use the probe store for live state or install credentials into an agent to work around it.

Use order `text` (100-byte maximum) for setup family when actual readback exists. If unavailable or unknown, use SCALP. Require actual broker fill time for its deadline; never relabel order creation/update time as fill time. Missing fill time requests an immediate protective EXIT rather than blocking all management. Nonempty order/position schema mapping and fill-time provenance still require acceptance.

`risk.py manage` consumes `now_utc`, actual `fill_time`, `fill_price`, `instrument`, `setup_family`, fresh `quote`, boolean `setup_invalidated`. STOCK needs a reconstructable `setup_stop`; TREND CALL needs `base_target_gain` in 0.30–0.60. TREND also needs `bars_since_fill` (end/close), verified `history_complete`, `momentum_fading`, `strong_fresh_signal`, optionally current resting `existing_target`.

Use highest candle close since the first actual fill minus a **fixed** `fill_half_spread`, taken from the first observed fill quote within 120 seconds of that fill. Preserve the haircut in the resting TP's broker `text`, recover it from complete order history, and reject conflicting values; never recompute it from the current spread. Widening the current spread therefore cannot lower the reconstructed ratchet. This remains a candle-close proxy, not historical executable bids. Past sentiment tightening can be forgotten after restart; `monotonic_verified: false` discloses the missing persistent stop envelope. Do not mount a Memory Store or use optional saved-stop arguments in this broker-only runtime. The +30% ladder boundary preserves the prior +25% envelope; +20% locks +15%.

SCALP call stop is −20%, target +20%, timeout 30 minutes; no TREND ratchet. Stock target is 0.75R SCALP or 2R TREND. Strong fresh signals can raise a TREND call target by ten points to a maximum twenty-point extension; establishing signal freshness is a caller obligation, not persisted state in this candidate.

`risk.py reconcile` receives `position_quantity`, broker `open_orders` (order_id/side/type/remaining_quantity/price), `target`, optional `exit_now`/`submit_unknown`. It returns exactly one next action: cancel stale/resting orders and confirm before replacement/exit; resolve an unknown submit before another mutation. It does not execute or wait for a broker. Never equate an order ID with a fill.

`lifecycle.py` plans one safe next action. `runtime.py` implements management-before-Scout, independent proposal audit, tested sizing, fresh quote/limit entry, partial-fill cancellation, one confirmed resting TP, software-stop exits, first-fill SCALP timeout and cancel-confirm-before-flatten through a broker port. TP prices round up to the next tick; events report both theoretical target and actual resting price. A rejected TP triggers an emergency market exit only after all prior sell orders are confirmed terminal. An uncertain submission or cancellation forbids an independent exit. Closed-market runs preserve resting protection and do not submit or retry. Managed positions, suppressed orders and errors are never quiet.

The broker port requires `snapshot`, `account`, `now`, `quote`, `tick_size`, `max_buy`, `submit`, `cancel` and `position_context`. `snapshot` must supply complete normalized orders/positions, exact account identity, fresh time, NAV, cash and current-ET-day realized/unrealized P&L. `position_context` must identify the first actual fill and its price, with `time_source: broker_fill`, plus complete since-fill bars; creation/update timestamps are not substitutes. Validate source units and fields before populating this contract.

`broker_data.py` normalizes recorded account/quote/candle/empty-history responses and builds captured MCP mutation requests. It deliberately refuses a nonempty book: raw status, position and actual-fill mappings are not implemented. A request object is not a broker-accepted order. Production transport, account-wide serialization, production management-first routing, management schedules through flatten and first-fill Slack delivery remain unbuilt. Do not release based on the replay alone. Runtime daily/floor latches last only within one `Runtime` instance and cannot preserve a recovered breach across new sessions; ordinary files are not persistent state.

## Session phases (Part 3)

`lifecycle.mode(now_utc)` classifies every run: `CLOSED` outside 04:00–20:00 ET, weekends and Nov 26; `PREMARKET` 04:00–09:30; `ENTRY` inside the regular entry window; `MANAGE` between windows; `OVERNIGHT` 15:45–16:00 ET on Mon–Thu except Nov 25; `EXTENDED` 16:00–20:00; `FLATTEN` from 15:45 ET on Wed Nov 25 and any Friday, and from 12:45 ET on Nov 27. Only `ENTRY` admits new proposals; every other open phase manages positions only, and `CLOSED` mutates nothing.

Outside regular hours every submission is LIMIT: an exit prices at `bid × 0.99` (long) or `ask × 1.01` (short), rounded to the tick, and one re-price per cycle is allowed; a second attempt and any non-limit order are refused as EXPECTED without retry. Regular-hours exits are unchanged (option: bid limit then market after two attempts; stock: market).

At `OVERNIGHT` a LONG is kept only when it is in profit, its software stop is at or above the fill price, and the bid is above the fill price; it is trimmed to `max(1, original_qty // 2)` by a bid limit and then protected. A long CALL follows the same test and also needs at least 5 calendar days to expiry (parsed from `US.<TICKER><YYMMDD><C/P><strike>`); half is whole contracts, so a single contract is kept whole. Stock shorts, long puts and short-dated calls are closed. Everything else is closed. A SHORT is never held overnight.

`FLATTEN` closes every position and cancels every order, including resting targets, and no phase-dependent override (daily loss, drawdown) may skip it. `risk.interest` charges overnight carry at 6%/yr on short notional and 4.8%/yr on long notional; `Runtime` emits `CARRY` events and subtracts accrued carry from the P&L the entry gate reads. A rich-IV or event flag on a CALL reduces the call to half size and logs `RICH_IV` rather than skipping the entry silently; spread execution remains selection-only.

`tests/run_part3_tests.py` covers the phase table, the overnight trim, overnight CALL holds and expiries, pre-market bid-limit exits, SHORT entry/exit, rich-IV logging and carry.

## Proposal audit

Pass `scanner_input`, optional per-ticker `option_inputs`, verbatim Scout JSON Lines as `text`, fresh `now_utc`, Guard-rebuilt `position_count` and boolean `reconciled` to `phase1.py audit`. It recomputes scanner/selector results and checks exact typed JSON values; duplicate JSON keys, malformed lines, missing/duplicate tickers, unknown sides, stale cycles or contradictory assertions become ERROR. All-HOLD is quiet only with exactly seven validated proposals and a known-flat, reconciled broker book. Code output must reach Guard unchanged; a Coordinator-authored summary is not evidence.

Stage 2 tickets are audit records, never authorisation or a prerequisite for entries, stop checks, exits or flatten. A future integration must call Guard management first, then Scout, then this audit, and continue management through flatten. Do not claim those routing changes are live from this package alone.
