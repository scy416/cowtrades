---
name: mag7-orb-scan
description: Deterministic, read-only opening-range scan for the Magnificent 7 (AAPL, MSFT, GOOGL, AMZN, NVDA, META, TSLA) plus a QQQ market filter. Normalises quotes and today's 15-minute candles into one JSON input, then evaluates the PRD entry conditions 1-5 and 7 in both directions — breakout above the opening-range high and breakdown below the opening-range low — with plain arithmetic, and prints pass/fail per ticker and side with every number it used. Includes a second script that picks one long call or long put contract from a chain snapshot by expiry, delta, open interest, spread and a premium cap. Proposes nothing and orders nothing.
allowed-tools: Bash, Read, Write
metadata:
  version: 2.2.1
  requires:
    mcp_servers:
      - moomoo
---

# Mag 7 opening-range scan

Turns market data into a deterministic verdict per ticker. The arithmetic lives in
`scripts/scan.py` so it is identical on every cycle and can be unit-tested offline. The agent
collects data and relays the verdict; it does not compute or re-derive percentages in its head.

`scripts/scan.py` is standard-library Python 3.8+. It makes no network calls, holds no credentials
and has no order capability. It reads one JSON file and prints one table.

## Deployment status

Version 2.2.1 is local hardening of the legacy strategy, not the approved bullish Phase 1 release.
The production Scout remains pinned to `1795042420477373`; Guard has no skill bound.
Do not treat local test results as evidence that the cloud runtime uses these scripts.

## Universe

Trade only AAPL, MSFT, GOOGL, AMZN, NVDA, META, TSLA. QQQ is a filter input and is never traded.

## Definitions

| Term | Definition |
| --- | --- |
| Bar time | Each 15-minute bar carries its **end** time, matching moomoo's `time_key`. The bar ending 09:45 ET covers 09:30–09:45. |
| Opening range (OR) | The high and low of the bars ending 09:45 ET and 10:00 ET. `ORH` = the higher of their highs, `ORL` = the lower of their lows. Both must be closed. |
| OR width | `(ORH - ORL) / ORH`. Pass only 0.4% to 2.5% inclusive. |
| Breakout | A **closed** 15-minute bar ending after 10:00 ET whose close is strictly above `ORH`. An unclosed bar never counts. Drives the long side. |
| Breakdown | A **closed** 15-minute bar ending after 10:00 ET whose close is strictly below `ORL`. The short-side mirror of a breakout. |
| Chase | `(last - ORH) / ORH`. Pass only at or below 1.0%. |
| Chase (short) | `(ORL - last) / ORL`. Pass only at or below 1.0%, i.e. the price is no more than 1.0% **below** `ORL`. |
| QQQ filter | Direction-matched. Long: QQQ last strictly above its 09:30 ET opening price. Short: QQQ last strictly below it. Equality fails both. |
| Freshness | Quote timestamp no more than 120 seconds before the scan time. |

The two sides are mirrors and mutually exclusive in practice: a close above `ORH` cannot also be a
close below `ORL`. The long rule is PRD condition set A, the short rule is condition set B.

## Entry window (condition 1)

| Day | Entries |
| --- | --- |
| 2026-11-18 … 2026-11-25 | 10:00–15:00 ET |
| 2026-11-26 (Thanksgiving) | none, market closed |
| 2026-11-27 (half day) | 10:00–12:00 ET |
| weekends | none |

SGT = ET + 13h. No pre-market or after-hours evaluation. November 2026 is EST: UTC − 5.

## Step 1 — market clock, then the window check, before any data

`--now` is always the **market clock**, never the sandbox clock. Get it first, from moomoo:

1. `quote_market_state` for `{"market": "US"}` — use its server time when it carries one.
2. If it does not, use the newest quote's `data_time` / `update_time` from the snapshot, QQQ first.

```bash
python3 scripts/scan.py --window-only --now <market clock> \
  --now-source "quote_market_state.US.<field>" --system-clock <sandbox clock, ISO-8601 UTC>
```

Prints `OPEN …` or `CLOSED …`, then the market clock in UTC/ET/SGT with its source and the skew
against the sandbox clock. Outside the window, emit HOLD for all seven tickers and stop: no quotes
are fetched.

`--now` accepts modern Unix epoch seconds, milliseconds, microseconds and nanoseconds, as numbers
or numeric strings, plus ISO-8601 with `Z`, `z` or an explicit offset. Numeric strings take the epoch
path before ISO parsing. Reject non-finite, non-positive and timezone-free timestamps. These are Unix
epoch units, not permission to interpret elapsed session counters such as `traded_seconds` as epochs.
The 19 November event review found numeric-string failures as early as 10:15 ET; the 12:15 ET value
`1795108532128` was another instance, not the first failure.

If the market clock cannot be obtained at all, run nothing: emit HOLD for all seven tickers with
the reason `market clock unavailable`. Never fall back to the sandbox clock.

## Step 2 — collect data

Ten MCP calls per cycle, then one file. Nothing is computed by hand.

| Purpose | Tool | Arguments |
| --- | --- | --- |
| All eight quotes, one call | `quote_market_snapshot` | `{"code_list": ["US.AAPL","US.MSFT","US.GOOGL","US.AMZN","US.NVDA","US.META","US.TSLA","US.QQQ"]}` |
| Today's 15-minute bars, one call per ticker | `quote_cur_kline` | `{"symbol": "US.AAPL", "ktype": 7, "autype": 1, "num": 26}` |
| Headlines, passing tickers only (step 4) | `news_search` | `{"keyword": "AAPL", "page_size": 5, "sort_type": "TIME"}` |

Field mapping — copy, do not reinterpret:

| Input field | Source field |
| --- | --- |
| `tickers.X.quote.last` | `snapshot_list[].last_price` |
| `tickers.X.quote.bid` / `.ask` | `bid_price` / `ask_price` |
| `tickers.X.quote.ts` | `update_time` (epoch milliseconds, pass through unchanged) |
| `tickers.QQQ.open_0930` | QQQ's `open_price` from the same snapshot |
| `tickers.X.bars_15m[].end` | `kline_list[].time_key` (epoch milliseconds, bar **end**) |
| `…open` / `.high` / `.low` / `.close` | `open_price` / `high_price` / `low_price` / `close_price` |

Do not pass `closed`: the scanner derives it from each bar's end time versus `now_utc`. Never drop
the in-progress bar; the scanner ignores it.

## Step 3 — scan

```bash
python3 scripts/scan.py --input <dir>/scan-input.json --json <dir>/scan-out.json
```

- Exit `0` means the scan ran; the verdicts are in the table and in `scan-out.json`.
- Exit `2` means the input was malformed and the message on stderr names the offending field. That
  is HOLD for the affected tickers, not a reason to repair the file by hand.

The table prints a `TICK SIDE COND SCOND ORH ORL WIDTH% 15M CHASE% QQQ% REASON` header and one row
per ticker: the side that passed (`LONG`, `SHORT` or `NONE`), the first failing long condition, the
first failing short condition, `ORH`, `ORL`, width %, the latest 10:00+ ET close, the chase %, QQQ's
move vs its open, and the long-side reason. A `SHORT PASSED: …` line follows the `PASSED: …` line so
a short entry is visible without reading the JSON.

## Step 4 — event filter, only for tickers the scan passed

Condition 6 is not in the scanner. For each passing ticker only, run the moomoo news search and
judge whether a breaking headline is a major negative (lawsuit, guidance cut, regulator action).
A ticker that failed conditions 1–5 or 7 needs no news call: it is already HOLD.

The earnings half of condition 6 is the static note: all seven Mag 7 names reported before the
window and none report between 2026-11-18 and 2026-11-28.

## Input file contract

One object. Any other shape, a missing key or a naive timestamp is a hard error (exit 2).

```json
{
  "now_utc": "2026-11-19T15:20:00Z",
  "market_clock_source": "quote_market_state.US.server_time",
  "system_clock": "2026-11-19T15:20:04Z",
  "entries_today": {"AAPL": 0},
  "tickers": {
    "QQQ": {
      "quote": {"last": 660.10, "bid": 660.09, "ask": 660.11, "ts": "2026-11-19T15:19:55Z"},
      "open_0930": 659.40
    },
    "AAPL": {
      "quote": {"last": 232.90, "bid": 232.89, "ask": 232.91, "ts": "2026-11-19T15:19:50Z"},
      "bars_15m": [
        {"end": "2026-11-19T14:45:00Z", "open": 230.15, "high": 232.40, "low": 230.05, "close": 230.85},
        {"end": "2026-11-19T15:00:00Z", "open": 230.85, "high": 232.35, "low": 230.35, "close": 232.20},
        {"end": "2026-11-19T15:15:00Z", "open": 232.20, "high": 233.25, "low": 232.15, "close": 233.20}
      ]
    }
  }
}
```

| Field | Rule |
| --- | --- |
| `now_utc` | Required. The **market clock**: ISO-8601 with `Z` or an offset, or epoch s/ms/us/ns. Copy it from `quote_market_state` or the newest QQQ quote; never from the sandbox. Drives condition 1 and the freshness test. |
| `market_clock_source` | Required, non-empty. The tool and field `now_utc` came from, e.g. `quote_market_state.US.server_time` or `quote_snapshot.US.QQQ.update_time`. A missing or blank source is a hard error: an origin-less clock is a sandbox clock. |
| `system_clock` | Optional ISO-8601 UTC, the sandbox clock. Used only to measure disagreement. Skew over 2 minutes sets `skew_flag`; skew over 15 minutes is a hard error (exit 2), because one of the two clocks is wrong and the scan will not pick one. |
| `entries_today` | Optional map, ticker to count. Absent means no entry is recorded for that ticker, and the scanner says so; Guard's R8 remains the authority against the broker. |
| `tickers` | Required. Must contain all seven Mag 7 symbols plus `QQQ`. |
| `tickers.*.quote` | Required: `last`, `bid`, `ask`, `ts`. |
| `tickers.*.bars_15m` | Required, non-empty. Each bar: `end`, `open`, `high`, `low`, `close`, optional `closed`. `end` must fall on a 15-minute boundary in ET; duplicates are an error. |
| `tickers.QQQ.open_0930` | Required for QQQ only. |

`end` and `ts` accept the same epoch units and ISO-8601 offsets as `--now`. Copy actual timestamp
fields unchanged; never infer ET from a bare clock. All prices must be finite, quotes positive and
not crossed, and opening ranges satisfy `0 < low <= high`. Entry counts must be non-negative
integers. QQQ must have a positive open and a fresh quote during the entry window. A future bar
cannot become closed through a supplied `closed: true`. Chase checks use unrounded prices.

## Output

`--json` writes the full object: `now_utc`, `now_et`, `now_sgt`, `window_open`, `window_note`,
`market_clock_utc`, `market_clock_et`, `market_clock_sgt`, `market_clock_source`,
`system_clock_utc`, `skew_minutes`, `skew_flag`, and one `results` entry per ticker with `pass`,
`failed_condition`, `reason`, `or_high`, `or_low`, `or_width_pct`, `last_15m_close`,
`last_15m_end_et`, `quote_last`, `chase_pct`, `qqq_price`, `qqq_open_0930`, `qqq_pct`, `quote_ts`,
`quote_age_s`, `entries_today`, plus the direction fields `side` (`LONG` / `SHORT` / `NONE`) and
`any_pass`, and a `short` object: `pass`, `failed_condition`, `reason`, `breakdown_close`,
`breakdown_end_et`, `quote_last`, `chase_below_pct`, `or_high`, `or_low`, `or_width_pct`,
`qqq_price`, `qqq_open_0930`, `entries_today`.

`pass` and `failed_condition` remain the **long-side** answer; they are what Guard's R13 reads. The
short answer is `short.pass` and `short.failed_condition`, and `side` / `any_pass` are the fold of
the two. Never infer the side from `pass` alone. Both sides report `failed_condition: 1` when the
window is shut.

Copy `market_clock_utc`, `market_clock_source`, `system_clock_utc`, `skew_minutes` and `skew_flag`
into every proposal line, so the clock each verdict used is on the record.

Cost fields still belong to Scout. Long: `limit_price` = ask × 1.0005, `stop_price` =
max(`ORL`, entry × 0.985), `target_price` = entry + 2 × (entry − stop). Short: entry = bid,
`limit_price` = bid × 0.9995, `stop_price` = min(`ORH`, entry × 1.015), `target_price` =
entry − 2 × (stop − entry). The scanner does not size positions, does not read equity and never
touches an order.

## Step 5 — option selection, only for a ticker that passed a side

A long side that passes may be expressed as one long call; a short side that passes may be expressed
as one long put. It is an alternative to the stock entry, never an addition, and when no contract
passes the entry is the stock. `scripts/select_option.py` makes that choice deterministic.

```bash
python3 scripts/select_option.py --input scan-opt-in.json --json scan-opt-out.json
```

Standard-library Python, no network, no credentials, no order path. Exit 0 means it ran (whatever
the verdict); exit 2 means malformed input, with the message on stderr and no verdict written.

**The chain call gives metadata only.** `quote_option_chain` returns `code`, `option_type`,
`strike_price`, `strike_time`, `option_standard_type` and `lot_size` — no prices, no greeks, no open
interest. Pricing, delta, IV and open interest come from `quote_market_snapshot` on the contract
codes, in one call of up to 400 codes. Expiries are `strike_time` grouped, and the field that decides
the 5-day rule (`option_expiry_date_distance`) only exists in the snapshot result, so the selector is
always fed snapshot rows.

**Put deltas are negative.** moomoo reports a put's delta between −0.10 and −0.79. Every delta
comparison in the selector is on the magnitude: a put at −0.51 is treated as 0.51. A filter written
as `0.40 <= delta <= 0.60` rejects every put, which is exactly the defect the tests now cover.

**IV arrives as a percentage.** `option_implied_volatility` is 58.779, not 0.58779. It is used only
to derive a delta when the chain omits one, and the selector divides by 100 when the value is above
3.0 before pricing.

### Option input contract

One JSON object:

| Field | Required | Meaning |
| `now_utc` | yes | The market clock, ISO-8601 with an offset. A bare epoch number or numeric string is also accepted. |
| `direction` | yes | `CALL` for a long above the opening-range high, `PUT` for a long below the low. |
| `underlying` | — | The ticker, copied into the output. |
| `stock_last` | — | The underlying's last price; used only to derive a missing delta. |
| `max_premium_usd` | — | Default 1000. The most one contract may cost. |
| `min_days_to_expiry` | — | Default 5, calendar days. |
| `max_spread_pct` | — | Default 5.0, of the mid. |
| `min_open_interest` | — | Default 500. |
| `max_quote_age_seconds` | — | Default 120. A contract quote older than this is dropped. |
| `contracts` | yes | The snapshot rows. |

Per contract, `code`, `expiry`, `type`, `strike`, `bid` and `ask` are required. `delta` is used when
present and never invented when absent unless `iv` and `stock_last` are both supplied. `open_interest`
is required for the open-interest filter: a missing value drops the contract rather than being read
as zero or as enough. `standard` defaults to true and `false` drops the contract. A missing, invalid,
future or older-than-120-second `ts` drops the contract; it never defaults to `now_utc`.

### Option output

`--json` writes `decision`, `reason`, `expiry`, `days_to_expiry`, `chosen`, `contracts`,
`underlying`, `direction`, `now_utc`, `now_et`, `script_sha` and `contracts_considered`.

- `decision: "TRADE"` — one contract passed every filter; `chosen` carries its `code`, `type`,
  `strike`, `expiry`, `bid`, `ask`, `mid`, `spread_pct`, `delta`, `delta_source`, `open_interest`,
  `limit` and `premium`.
- `decision: "STOCK"` — nothing passed; `reason` names the filter that removed the last candidate.

`contracts` is one auditable row per contract in the snapshot, `verdict` `kept` or `dropped`, with
`note` giving the exact reason: `other_expiry`, `non-standard contract`, `quote is N s old`,
`no two-sided quote`, `ask below bid`, `open interest N under 500`, `spread N% of mid over 5.00%`,
`delta missing and cannot be derived`.

Numbers: `limit` = mid + 0.25 × (ask − bid), to 4 decimals, so it stays below the ask; `premium` =
`limit` × 100. The step-out rule is in the output's `reason` as `stepped out to strike X, delta Y,
$Z` — same expiry, one strike further out, delta magnitude never under 0.35 and never higher than
the contract that failed the cap.

The selector does not size the position, does not read equity and never touches an order. Guard
recomputes spread, limit and premium from its own snapshot and rejects if its figures disagree.

## Tests

```bash
python3 tests/run_scan_tests.py
```

66 cases, including 9 numeric-integrity regressions: epoch s/ms/us/ns and offset equivalence,
invalid epochs, non-finite prices, positive uncrossed quotes, future bars marked closed, unrounded
chase boundaries, invalid entry counts, QQQ freshness and a positive QQQ open.
The long side keeps its 42: each condition pass and fail, both width boundaries, the 1.0%
chase boundary, unclosed and time-inferred bars, stale quotes, missing opening-range bars, missing
tickers, naive timestamps, misaligned bar times, epoch ms and s, the CLI window check and the exit-2
path, and the clock cases — in-window, out-of-window, missing market clock, missing or blank clock
source, a skewed sandbox clock that leaves the verdict with the market clock, a sub-2-minute skew
that does not flag, a skew past 15 minutes that refuses to scan, and the source/skew line printed by
the window gate.

The short side adds 7: a breakdown that passes with QQQ below its open, a QQQ-above-open veto on
condition 5, a chase more than 1.0% below `ORL` refused on 4, the width band on 3, an existing
entry on 7, a closed window failing both sides on 1, and no breakdown failing on 2.

The clock formats add 6: epoch milliseconds, epoch seconds, ISO-8601, a numeric string equal to the
numeric form, a numeric `now_utc` inside the input file, and `"0"` refused with "must be positive".

```bash
python3 tests/run_option_tests.py
```

39 cases for the option selector, including 5 timestamp-integrity tests covering epoch units and
offsets, invalid epochs, missing timestamps, future quotes and the exact 120-second boundary.
Selection: the delta closest to 0.50 wins, the limit is mid plus a
quarter spread and the premium is a hundred times the limit, the limit stays below the ask, and puts
use the same rule with a negative delta. Filters: an expiry under 5 days is skipped and one with no
expiry far enough out trades the stock, a 30%-wide spread is dropped, thin and missing open interest
are dropped and not guessed, a one-sided quote is dropped, a stale quote is dropped, and the wrong
type is ignored. Premium cap: a contract inside the cap is taken as is, an expensive at-the-money
contract steps one strike out, it steps out again when the first step is still over, it never steps
below the 0.35 delta floor, and it never crosses back to a higher delta. Delta fallback: a delta is
derived from IV when the chain omits it, and a contract with neither delta nor IV trades the stock.
Malformed input: missing, empty or non-numeric contracts, a bad direction, a naive timestamp and a
string strike all exit 2, while epoch milliseconds are accepted. Real chains, copied verbatim from
`quote_market_snapshot`: QQQ 2026-11-27 is too thin to trade calls and too far out for puts, AAPL
2026-11-27 has no contract left inside the band because its weeklies are 6–12% wide, and NVDA
2026-11-27 trades the 150 call and the 150 put and steps out to 152.5 and 148 when the cap bites.
