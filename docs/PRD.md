# PRD — Scout & Guard Mag 7 Trading Agents

> **2026-11-20 22:05 SGT / 09:05 ET — Phase 1 NOT LIVE; runtime candidate packaged.** HOTFIX LIVE: missing tickets never block entries or management, and malformed Scout output routes to Guard management as ERROR, not quiet. Production otherwise remains unchanged. The current deadline is **2026-11-21 01:00 SGT / 2026-11-20 12:00 ET**; it has not passed at this record. Earlier 22:15 deadlines and stop-on-first-blocker instructions below are historical and superseded.
>
> The broker-only runtime implements management before Scout, independent code audit, sizing, limit entry, actual-fill evidence checks, one resting TP, cancel-confirm-before-exit, option bid-limit/retry/market exits, stock market exits and the exact 30-minute SCALP deadline. Focused suites pass: runtime 36, lifecycle 34, broker-data/request builder 23, replay 6; earlier unchanged risk suite 64. No full-suite rerun or cutover. The local ZIP and source hashes are recorded in `tests/runtime-candidate-manifest-20261120.json`; it is not uploaded or pinned.
>
> **No Memory Store:** use the highest closed candle close since actual first fill minus a **fixed first-observed-fill half-spread**, recovered from broker TP remarks. The observed quote must be fresh and within 120 seconds of the actual first fill. Widening the current spread no longer lowers this reconstruction; it is still not historical executable-bid data. Setup comes from entry text, unknown → SCALP. Day-start equity derives from NAV minus realised/unrealised P&L; no fabricated zero from missing data. The $75,000 floor and −8% daily latches persist only within one Runtime instance; a recovered breach or prior sentiment tightening may be forgotten after restart. Long stock/calls only; $5,000 premium per trade, $25,000 total and six-position limits remain the target.
>
> **Remaining gates are UNBUILT, not merely unverified on a flat account:** nonempty raw broker status/first-fill mapping, production MCP transport, account-wide serialization and management scheduling through flatten, and first-live-fill Slack delivery. Only the in-memory `ReplayBroker` implements the injected runtime port. Request objects captured in tests are not broker-accepted orders. A denied Read/Bash grant on the read-only probe was not retried. No post-22:30 live-data acceptance run has occurred; earlier cloud tests/data collection are not acceptance of this runtime. Exact bid/equity-history APIs and the flat book are not blockers.
>
> Actual recorded AAPL/QQQ replay produced 19 AAPL HOLD cycles and no qualifying bullish trade; missing-universe data and QQQ turnover anomalies stay ERROR. A separate explicitly synthetic lifecycle fills at $1.53, rests TP $1.99, advances stop $0.9945 → $1.53 → $1.7595, confirms TP cancellation and exits by bid limit. All four order/cancel requests are captured locally; zero broker mutations. Synthetic fills, quote proxies, zero fees and immediate-cancel assumptions are disclosed in `tests/runtime-replay-20261120.json`.
>
> **Phase 2 superseding scope: native stops and bull call debit spreads only; no hedges.** Phase 1 must be live first. Native stock/option stop, stop-limit, trailing stop, bracket/OCO and spread tests are NOT TESTED in this attempt, with no order IDs or activations; they wait until Monday, 2026-11-23, unless redirected. Never rest independent TP and stop sells without OCO. Spread long leg fills first; short leg closes first. On the first Phase 1 fill, Guard must relay fill price, TP ID, initial stop and ratchet inputs, and exit if protection cannot be established.


Nov 18, 2026 · @LawnMower272

## Revised owner decision — 2026-11-20 18:09 SGT / 05:09 ET, candidate not released

The owner accepts approximate broker reconstruction. This supersedes the earlier exact executable-bid/equity-history gates and the unconditional no-new-storage restriction below. The deadline remains 22:15 SGT / 09:15 ET; it has not passed at this update. Production remains Scout v12 / Guard v11 / Coordinator v9 until the complete revised acceptance passes.

- Memory Stores were tested: independent session A wrote and B read; a Coordinator child wrote and an independent Coordinator child read. REST conditional writes rejected a stale `content_sha256` with HTTP 409. Agent-runtime Read/Write/Edit do not expose that precondition, so the full conditional-runtime gate failed. The isolated probe store is not mounted on production; no credentials were copied to a sandbox or store.
- Therefore use the authorised fallback: highest candle close since actual fill minus half the current spread; day-start equity = net assets minus today's realised P&L minus current unrealised P&L; check the $75,000 floor each cycle; recover setup from order `text`, otherwise SCALP. Never relabel order creation time as fill time. Missing actual fill time/price or stock setup stop requests protective EXIT, not a blanket management halt.
- **Approximation disclosure:** a wider current spread can reduce the high-water proxy and its reconstructed stop; it is not strictly monotonic. Past sentiment tightening and recovered daily/floor breaches can be forgotten without verified persistent state. The candidate reports this explicitly and does not claim strict/permanent guarantees. These accepted history limitations are not reinstated as release blockers.
- The only authorised persistent fields, if the runtime conditional gate is later proven, are highest enforced stop per position, setup family, day-start equity, daily-loss latch and floor latch. No position log, fill-time cache, signal log or credentials were authorised for that store.
- Candidate arithmetic now implements TREND/SCALP, IV-stressed call selection, cash-only sizing, revised limits, approximate software exits, target reconciliation and exact raw-input proposal audit. Tests: **60 strategy/audit + 63 risk + 66 legacy scanner + 39 legacy selector + 39 dashboard = 267 local passes**. Unknown/malformed/contradictory proposals and scanner data errors cannot become quiet.
- Immutable candidate skill `skill_00vwsuddnwc1ssahe23c` version `1795168408437569` is pinned only on isolated candidate Scout and Guard. All 12 downloaded files exactly match local sources; the four executed Python source hashes match locally. The runtime ZIP hash matches upload metadata (`9b91a6c4…`), while the downloaded ZIP has a different container hash (`9b9d435e…`) but identical contents. Full hashes are in `tests/phase1-candidate-20261120.json`. Production Scout still pins `1795042420477373`; production Guard has no skill.
- Isolated no-order Coordinator rehearsal `sess_00w20ddeb7g1s3j1qe4z` completed at 18:04:11 SGT / 05:04:11 ET: **228 packaged tests passed**, Guard-management → Scout → independent Guard code audit ran, and seven canonical CLOSED/HOLD rows passed audit as VALID/quiet. The exact competition account was flat with $100,000 net assets and complete empty history; child results report nine broker reads and zero mutations, with mutation tools denied. Session ended idle, cost 10.83 credits. The 228 tests overlap the local total, not 228 additional cases. This passes package/closed-window orchestration checks, not nonempty execution or full Phase 1 acceptance. Production prompt hashes/pins/flags were re-read unchanged at 18:09:51 SGT; all eight schedules remain unchanged.
- The optional one-share AAPL order-test session was denied by the platform. A read-only session listing for its isolated template returned empty; no test session or order was created. No retry or alternate route was used.

Still required before production cutover: a verified broker adapter for nonempty positions/orders/actual fill-time provenance, execution reconciliation and tick/exposure/max-quantity inputs; management-first execution and management through flatten with account-wide mutation serialization; complete isolated acceptance. Neither the pure functions nor the no-order candidate templates implement the production execution adapter. Keep existing production configuration while these gates are not green; no claim that Phase 1 is live.

## Earlier decision — superseded by the revised owner decision above

**Historical 17:01 SGT withholding record, not the current history requirements.** This is not a completed implementation or a successful strategy rehearsal. Production remains Scout v12, Guard v11 and Coordinator v9. The baseline below still describes the live strategy, including directional SHORT/PUT entries and the old −1.5% daily / −5% drawdown limits. Neither their retirement nor the new risk limits has been deployed.

### Delivery status

- Local dashboard: distinguishes proposals, orders and fills; explains reported quiet cycles; gives plain-English Scout/Guard evidence and same-day report rollups with missing details explicit. A Coordinator quiet label is not independent validation of seven proposals.
- Local legacy scanner/selector v2.2.1: epoch seconds/milliseconds/microseconds/nanoseconds and ISO offsets, finite/positive quote validation, future-bar protection, unrounded chase checks, entry-count checks, QQQ freshness, and no assumed option timestamp. Tests: scanner 66, selector 39; dashboard 39. These 144 tests do **not** cover the new strategy.
- Not implemented: the new TREND/SCALP strategy, IV-aware sizing, full proposal assertion validator, broker-history ratchet, management-first routing, management after the entry cutoff, and removal of the missing-ticket block. No new package uploaded or pinned; no full isolated no-order strategy dry run.
- No production prompt, control, skill binding or schedule changed; no order or new runtime storage. The optional one-share AAPL test was skipped because fill/readback and reliable reconciliation remained unverified. Native-stop tests are outside Phase 1.

### Broker-only release gates and evidence

Read-only probe `sess_00w1tv1scmxogqu0hlth` made nine reads and zero mutations. It verified acc_id 5829927, the exact competition name and market_id 100; returned net assets $100,000, empty positions and empty paginated order history. Cash fields included `total_asset`, `balance`, `realized_profit: null` and `unrealized_profit: null`, but no day P&L, day-start equity or equity series. Daily adjusted bars, five-minute bars, fifteen-minute bars, option metadata and historical IV were available. This was a capability probe, not strategy acceptance.

Schema-only probe `sess_00w1uv8v7979cgl3wf8h`, final event `evt_00w1vbiv16igxqh84h5a` at 08:59:49Z / 16:59:49 SGT, completed with zero tool calls. It found:

| Requirement | Evidence and unresolved gate |
| --- | --- |
| Entry TREND/SCALP marker | `sim_trade_input_order.text` exists, up to 100 bytes, stored only. A compact ASCII tag fits; actual readback in order history is not proven by empty history or the input schema. Do not invent a missing marker. |
| Actual fill time | No documented simulated fill-response schema or separate fills tool. Order creation/update times are not fill times. First/partial fill timing and deadline reconstruction remain unverified. |
| Best executable price since fill | Only realtime order book and latest trade ticks are exposed, not historical bids with complete since-fill coverage. OHLC highs and last trades are not executable bid history; current quotes cannot reconstruct a past high-water mark. |
| Daily −8% loss and $75,000 floor | Current net assets are available; day-start equity/day P&L and historical breaches are not established. A recovered snapshot cannot prove a prior daily stop or permanent floor breach. |
| Sentiment tightening and TP extensions | Best historical price alone cannot recover an earlier tighter sentiment stop or count past unique positive signals. A replayable signal history or durable marker is needed. |
| Orders and restart reconciliation | Sim schemas expose limit=1, market=3, buy=1, sell=2, and an extended-session enum. No dedicated active-order tool is exposed; history coverage of working/partial orders and note readback must be proven before relying on it. |

These are limitations of the exposed interface/evidence, not a claim that the broker offers no such capability anywhere. Do not substitute real-account APIs or equate permission-filtered tool absence with server-wide absence. No order mutation was needed to identify the blocking historical-data gap.

**No silent substitutes:** do not use trade-bar highs for executable bids, creation time for fill time, current NAV for a permanent halt latch, or fresh session-local files for durable state. If entry tags cannot be read back, the smallest alternative is a verified durable order-ID-to-setup mapping; that would require relaxing the no-new-storage constraint and is not authorised tonight. Even a working entry tag does not solve ratchet or risk-history persistence.

### Approved Phase 1 target specification — subject to the revised fallback decision above

1. **Cycle and controls.** Guard first rebuilds broker state, reconciles orders, checks stops/deadlines and manages existing positions before Scout. Management continues every 15 minutes through the entry cutoff until the independent flatten; serialize account mutations across cycle/flatten runs. Then Scout scans, code validates exactly one proposal for each Mag 7 ticker, and Guard independently checks fresh evidence before any entry. Malformed, duplicate, missing, unknown or numerically contradictory proposals produce ERROR and reach Guard, never quiet. Only validated all-HOLD, flat, reconciled cycles can be quiet. Stage 2 tickets are audit-only: missing history may block entries, never exits, stop checks or flatten.
2. **Scope and data.** Long stock and long calls only; QQQ is a read, never traded and never a hard veto. No spreads, shorts, puts or hedges in Phase 1. Retain competition dates, entry cutoffs and no options before 10:00 ET. Compute opening range 09:30–10:00, RTH VWAP, mean range of 20 prior closed 15-minute bars, warmed-up Wilder RSI14 on five-minute bars, and stock-minus-QQQ return since RTH open. Missing inputs block entry. Verify earnings, economic events and news; do not reuse the unsupported static earnings assertion.
3. **TREND.** Closed 15-minute ORH breakout with volume at least 1.5 times the same-time 10-session mean; or an uptrend pullback within 0.25 average range of rising VWAP/reclaimed ORH followed by a close back above it. Require relative strength at least +0.5 percentage points, above rising VWAP and a bullish closed trigger. QQQ below VWAP halves size. Use setup-specific invalidation/chase rules rather than applying the old OR-width/chase band universally.
4. **SCALP.** At least 1.5 average ranges below VWAP, RSI14 <30 and support within 0.25 average range of ORL/prior-day low/a $5 round number. Require reversal close above the prior 15-minute high or ORL reclaim after a break; low price alone is not a trigger. Half allocation, no conversion into TREND, one alpha entry per underlying per day. Stock or call delta 0.60–0.75, 7–14 DTE. Deadline 30 minutes from actual broker fill, not order submission or an assumed two punctual cycles.
5. **Options and IV.** Compute adjusted log-return RV10/RV20 annualised by sqrt(252), compare IV with their mean, report each separately. Expected expiry move = spot × IV × sqrt(DTE/365); compare planned-exit breakeven with expected move over that same shorter horizon, at most 70%. Reprice including remaining time, costs and an IV-drop scenario; report expiry strike-plus-premium breakeven separately. TREND delta 0.45–0.65, 7–21 DTE, never current-week expiry. Spread ≤5% of mid, OI ≥500 and fresh two-sided quotes. IV ≤1.1× RV is cheap/normal; IV >1.2× RV or an event reduces call size or uses stock, never a spread. Missing IV is not a liquidity failure. Refined IV rank is deferred.
6. **Software exits plus one resting target.** TREND call initial stop −35% of fill debit, target +30–60% based on model upside. Gain ladder: below +10% keep initial stop; +10% to <20% lock 0%; +20% to <30% lock gain minus 5 points; at ≥30% trail by 7 points. At +20%, stop is +15%. Take the maximum historical candidate stop: simply applying the piecewise function to the highest price can loosen the stop at the +30% boundary. Strong momentum, supportive QQQ and fresh positive news may add +10 points per new signal, at most +20 cumulative; fading momentum tightens to gain minus 3 points or exits. Previous tightening never reverses. Stock starts below setup support with a 2R target and the gain ladder measured from entry. SCALP call stop −20%, target +20%, reversal-low invalidation; stock stop below reversal low and target 0.75R. No TREND ratchet for scalps. Reconcile/cancel a resting TP before another close to prevent overselling; never duplicate exits on an unknown submit result. Flatten remains 15:45 ET (12:45 Nov 27): options bid limit → one retry → market; stock at market. Software checks cannot guarantee protection between cycles.
7. **Risk.** TREND call premium ≤min($5,000, 5% live equity); SCALP half. Total open plus pending premium ≤$25,000, at most six positions, single-name exposure ≤35% under the verified competition definition. Stock initial-stop risk ≤1% equity TREND / 0.5% SCALP. Daily loss ≤−8% of broker day-start equity stops new entries for that day; net assets <$75,000 flattens and permanently stops competition entries. Both must remain latched after a later recovery. Stay below 200 submitted orders/day, reserving at least 40 or a larger worst-case exit budget; entry budget never consumes the reserve. Exits continue under all entry halts. The old −1.5%/−5% limits are removed only at a complete release. $25,000 ×35% = $8,750: the daily threshold is not a guaranteed maximum loss.
8. **Acceptance before deployment.** Tested scanner, selector, sizing, assertion validator and monotonic ratchet; unknown/stale/missing input cases and restart replay; unique target reconciliation; fill-time scalp deadlines; risk latch replay and reserved exit capacity. Upload immutable package, verify returned/downloaded hash and pin the same numeric version on every runtime consumer, including Guard. Run one isolated no-order Coordinator rehearsal on live data with mutation tools denied; do not flip live Guard flags. Save prompts before changes, apply only if all gates pass, then re-read production configuration and verify the actual runtime package. Otherwise retain the current configuration.

### Phase 2 — weekend plan only

- Evaluate debit-spread construction, simultaneous-leg execution, partial fills, maximum loss and closing both legs; no short leg without verified defined-risk handling.
- Evaluate 25–50% portfolio-delta hedges only with verified delta units and hedge lifecycle; no standalone bearish bets.
- Test native stop/stop-limit/trailing/OCO support separately for stock and options, with a fresh explicit test scope and duplicate-exit protection.
- Resolve runtime conditional Memory Store writes before any production mount. The revised owner decision authorised tonight's isolated persistence probe, not extra stored fields: only highest enforced stop, setup family, day-start equity and daily/floor latches. Ordinary cross-session/child persistence passed, but runtime hash-conditioned writes remain unavailable. `reuse_session` is per schedule, not one account-wide shared session. No production store was mounted.
- Add reproducible IV rank/percentile with sufficient comparable history. Re-run release gates and isolated acceptance before any activation.

## Summary — current production baseline

Two Qoder Cloud Agents trade only the Magnificent 7 in the competition paper account, using one simple rule: the first clean break of the opening range, in either direction. **Scout** finds and proposes trades. **Guard** checks every proposal against fixed rules, places the order and manages the exit. Nothing reaches the broker without passing Guard.

- **Scope:** v1 baseline plus the short mirror, plus long single-leg calls and puts. Long and short stock, long options, cash only (no margin), regular US hours only, flat by the close every day, and no option ever held overnight. Options are live as of Version 15 and described at the end of this document.
- **Runs in:** Qoder Cloud Agents, Forward Mode, Moomoo MCP through a Vault, one schedule every 15 minutes.
- **Trading days left:** Nov 18, 19, 20, 23, 24, 25 and a half day on Nov 27. Nov 26 is closed.
- **Deadline:** submission Mon Nov 30, 23:59 SGT.

All times below are New York time (ET) with Singapore time (SGT) in brackets. In November, SGT is ET + 13 hours.

## Round 1: the goal

**Objective:** earn a steady, positive risk-adjusted return (Sharpe ratio) with small, explainable trades. Every decision, including every rejection, must be logged. Raw profit matters less than steady returns and clear evidence: 75% of the score is design, Qoder use and reusability.

**Success at the end of the window:**

| Measure | Target |
| --- | --- |
| Rule breaches reaching the broker | 0 |
| Decisions logged with evidence (incl. rejections) | 100% |
| Max drawdown from peak equity | under 5% |
| Distinct tickers traded | at least 3 (competition minimum) |
| Trading days the loop ran unattended without a fault | at least 4 |

**Universe: Magnificent 7 only.** AAPL, MSFT, GOOGL, AMZN, NVDA, META, TSLA. All are far above the $1 price and $500M market-cap floors. QQQ is read as a market filter but never traded.

**Signals (v1):**

1. **Opening range:** the high and low of each stock between 9:30 and 10:00 ET (22:30–23:00 SGT).
2. **Breakout or breakdown:** a 15-minute candle closing above the opening-range high (long) or below the opening-range low (short).
3. **Market filter:** direction-matched. QQQ above its 9:30 ET opening price allows longs; QQQ below it allows shorts.
4. **Event filter:** no earnings report for that stock today or before tomorrow's open, and no breaking headline that Scout flags as a major negative for that stock (lawsuit, guidance cut, regulator action).

No sentiment scores, options flow or AI pattern detection in v1. Add them only after the baseline runs cleanly.

## System design: Scout and Guard

Scout thinks and Guard acts. Each runs in its own session so Guard cannot be talked into agreeing with Scout.

|  | Scout | Guard |
| --- | --- | --- |
| Job | Scan the 7 stocks, check the signals, propose BUY, SHORT or HOLD with dated evidence | Check each proposal against rules R1–R13, place and manage orders, write the daily report |
| Moomoo access | Market data, news, earnings calendar (read only) | Market data plus the competition paper account |
| Can place orders | **Never** | Yes, the only path to the broker |
| Can start a trade | Yes, as a proposal | **Never**, only acts on Scout proposals |
| On missing or stale data | Outputs HOLD | Rejects |
| Output | One proposal per stock per cycle | Approve or reject with the rule that failed, then order, fill and stop records |

**Proposal format (Scout → Guard):** ticker, side (BUY, SHORT or HOLD), proposed limit price, stop price, target price, opening-range high and low, the scanner's verdict for both directions, QQQ check, earnings check, headline check, the account position read, and the timestamp of every quote used.

**The 15-minute loop (10:00–15:00 ET):**

&#91;embedded content: the 15-minute loop · Scout proposes, Guard decides\]

Scout reports open positions with its proposals, so the coordinator can skip Guard on a quiet cycle: no BUY, no SHORT and no open position means the coordinator relays Scout's seven lines, writes one quiet-cycle record and stops. Any BUY, any SHORT, any open position, or an unreadable position count still calls Guard. Flatten and daily-report runs always call Guard.

Each cycle also checks open positions for exits (target, move to breakeven, time stop). The 15:45 ET flatten runs as its own schedule.

## Round 2: entry and exit rules

Trade the first clean opening-range break in either direction — long above the high, short below the low — risk to a fixed stop, take profit at twice the risk, and always be flat by the close.

**Enter long (all must be true):**

1. It is between 10:00 and 15:00 ET (23:00–04:00 SGT).
2. A 15-minute candle has closed above the stock's opening-range high.
3. The opening range is between 0.4% and 2.5% of the price. Narrower is noise; wider puts the stop too far away.
4. The price is no more than 1.0% above the opening-range high, so we don't chase.
5. QQQ is above its 9:30 ET opening price.
6. The event filter passes: no earnings and no major negative headline.
7. This is the first entry in that stock today.

**Enter short (all must be true) — the mirror:**

1. It is between 10:00 and 15:00 ET (23:00–04:00 SGT).
2. A 15-minute candle has closed **below** the stock's opening-range low.
3. The opening range is between 0.4% and 2.5% of the price.
4. The price is no more than 1.0% **below** the opening-range low.
5. QQQ is **below** its 9:30 ET opening price.
6. The event filter passes.
7. This is the first entry in that stock today.

The two sides are mutually exclusive in practice: one close cannot be both above the high and below
the low. If the evidence is contradictory (for example a long pass and a short pass on the same
ticker), Scout emits HOLD. The QQQ filter is direction-matched rather than removed: a long needs QQQ
above its open, a short needs QQQ below it, and equality fails both.

**Order:** long is a buy limit at the current ask + 0.05%; short is a sell limit at the current bid −
0.05%. Cancel it if it hasn't filled by the next cycle (about 15 minutes). Mag 7 spreads are tight,
so a stepped entry isn't needed in v1.

**Exit (whichever comes first):**

| Exit | Long | Short |
| --- | --- | --- |
| Stop loss | max(ORL, entry − 1.5%), recomputed every cycle and enforced as a **software stop** | min(ORH, entry + 1.5%), same software stop |
| Breakeven and trail | Once the price reaches entry + 1R, stop = max(entry, price − 1R); exit at market when price ≤ stop | Once the price reaches entry − 1R, stop = min(entry, price + 1R); exit at market when price ≥ stop |
| Profit target | A resting sell limit at entry + 2R | A resting buy limit at entry − 2R |
| Time stop | Sell everything at market at 15:45 ET (04:45 SGT) | Same |

1R = |entry − stop|. **There is no broker-side stop on this account**: moomoo's paper order types are
market and limit only, so every stop is software. Guard recomputes the stop for every open position at
the start of each cycle from the broker's fills and the live price, and exits at market if the price is
already through it. The stop ladder therefore needs no memory — it is a pure function of the fill, the
opening range and the current price. The consequence is stated plainly: between cycles a breaching
price is unguarded, so a gapped move can lose more than 1R. The 15-minute cadence is the exposure.

**Session and holiday handling:**

| Day | Entries allowed (ET) | Flatten by (ET / SGT) |
| --- | --- | --- |
| Normal day | 10:00–15:00 | 15:45 / 04:45 next day |
| Wed Nov 25 (day before Thanksgiving) | 10:00–15:00 | 15:45 / 04:45 Thu |
| Thu Nov 26 | none (market closed) | — |
| Fri Nov 27 (half day) | 10:00–12:00 | 12:45 / 01:45 Sat |

No pre-market or after-hours trading in v1. Thinner volume there means wider spreads and partial fills.

**Evidence for the zero-trade session of 19 November.** Twelve cycles produced no entry. The cause was
not the entry rule: the scheduled cycle passed the market clock as a string (`--now 1795108532128`) and
the scanner's timestamp parser only recognised JSON numbers, so every cycle from 12:00 ET exited 2 with
no verdict at all. It is fixed in `scripts/scan.py` and the fix is unit-tested. The entry rule itself is
unchanged apart from the short mirror: 0.4–2.5% width and a 1.0% chase cap are wide enough for a normal
session, and loosening them would widen the stop distance and the loss per trade rather than find more
trades.

## Round 2: risk limits and approval

Each trade risks at most 0.5% of equity (about $500). Guard enforces every limit below with fixed checks, not LLM judgement. A proposal that fails any rule is rejected and logged with the rule number.

**Sizing:** shares = (0.5% of equity) ÷ |entry − stop|, rounded down, then capped so the position is at most 25% of equity. Example: entry $200, stop $197 gives 166 shares; 166 × $200 = $33,200 is over 25% of $100k, so it is cut to 125 shares. A short sizes the same way: the risk is the distance to the stop above the entry.

**Guard rules:**

| Rule | Check | Limit |
| --- | --- | --- |
| R1 | Ticker is in the Mag 7 list | AAPL, MSFT, GOOGL, AMZN, NVDA, META, TSLA |
| R2 | Order goes to the competition paper account | acc_id 5829927, account name matches exactly, market_id 100 |
| R3 | Time window and calendar | Entries only in the windows in Round 2; none on Nov 26 |
| R4 | Data freshness | Quote under 2 minutes old; proposal under 10 minutes old |
| R5 | Risk per trade | At most 0.5% of equity measured at the initial stop; the stop is 0.3%–1.5% below entry for a long and above entry for a short |
| R6 | Position size | At most 25% of equity per stock, long or short (competition cap is 40%) |
| R7 | Exposure | At most 3 open positions, long and short counted together; total at most 100% of equity (no margin) |
| R8 | One shot per stock | One filled entry of any side blocks every later entry in that stock that day |
| R9 | Daily loss limit | Stop new entries once the day's P&L reaches −1.5% ($1,500) |
| R10 | Drawdown kill switch | Halt all trading at −5% from peak equity until you review |
| R11 | Order budget | At most 20 orders a day, every order of either side counted (competition cap is 200) |
| R12 | Manual kill switch | No new orders while the KILL flag is set |
| R13 | Proposal source | Only Scout proposal JSON forwarded unchanged by the coordinator, with agent "Scout", a known side and the documented fields present |

**R2 account details (competition paper account):**

| Field | Value |
| --- | --- |
| acc_id | `5829927` |
| Account name | `Moomoo x Qoder AI Paper Trading Agent Challenge` |
| Market | US (`market_id` 100) |

Guard must confirm both the acc_id and the account name match exactly before every order. If either does not match (or the market is not 100), Guard halts, places no orders, alerts and logs the mismatch. Never fall back to another account — in particular never `5838840` (`US Margin Account [Paper Trading]`). The Guard template also carries `COMPETITION_ACCOUNT_ID=5829927` and `COMPETITION_ACCOUNT_NAME="Moomoo x Qoder AI Paper Trading Agent Challenge"` as a backup record; the live account record must still match.

**Who approves (earn autonomy in stages):**

| Stage | Who approves | Status on 2026-11-19 |
| --- | --- | --- |
| 1. Human review | You approve every order ticket in Slack. No reply within 5 minutes means no order | **Skipped by the owner's decision.** The owner authorised Stage 2 for this competition, covering only acc_id 5829927 |
| 2. Bounded automation | Guard approves on its own, inside R1–R13, and places the order in the same cycle. You are pinged only on exceptions (R9, R10, a rejected order, an error) | **Active.** Trading started 2026-11-19 10:00 ET / 23:00 SGT |
| 3. Proven autonomy | Guard runs inside these limits. Any limit change goes back to Stage 1 | Not used |

Stage 1 is skipped, so what replaces the approval gate:

- **R1–R13 are unchanged.** Stage 2 removes the human reply, not a single limit. R13 is new: only Scout proposal JSON forwarded unchanged by the coordinator may be acted on.
- **R12 in-prompt control.** Guard's control state is `{"stage": 2, "kill": false}` in a fixed block in its own system prompt. A malformed or missing block counts as `kill: true`, and Guard refuses any request to edit it.
- **Ticket IDs survive as logging only.** `T-YYYYMMDD-TICKER-NN` is recorded for the audit trail; nothing waits on it and nothing approves anything.
- **Notifications.** Every order, fill, stop, trail move, exit with P&L, rejection, error and R9/R10 trigger is returned in a `NOTIFY` block for the coordinator to relay. A quiet cycle posts nothing.
- **Stop mechanism.** The human halts by pausing the schedules and running a flatten — there is no in-band approval to withhold.
- **No broker-side stop exists.** The account supports market and limit orders only, so the stop is computed and enforced by Guard at every cycle. A position that is through its stop at the start of a cycle is closed at market immediately, and a position whose stop cannot be reconstructed is closed at market and reported as `UNPROTECTED`. The 15-minute cadence is the exposure: between cycles a breaching price is unguarded.

## Round 3: failure handling

When in doubt, don't trade. Protect the open positions, log what happened and tell you in Slack. **There is no broker-side stop on this account** — moomoo's paper order types are market and limit only — so the software stop swept at every cycle is the safety net, and the failure mode to accept is that a price which breaches the stop between two cycles is unguarded until the next one. The target is a resting limit at the broker and does not depend on a cycle.

| Failure | What the agents do |
| --- | --- |
| Quote missing or older than 2 minutes | Scout outputs HOLD for that stock; Guard rejects (R4) |
| Market clock unavailable or unparseable | Scout emits HOLD for all seven with `market clock unavailable`; the scan does not run on the sandbox clock |
| Moomoo MCP sign-in fails or the Vault isn't attached | No new orders. Slack alert. Software stops keep being evaluated once MCP is back |
| Competition account not found or name mismatch | Halt everything (R2) and alert. Never fall back to another paper account |
| Order rejected by the broker | Log the reason, retry at most once next cycle, then drop the trade |
| Order not filled by the next cycle | Cancel it and log it as unfilled. An order ID means submitted, not filled |
| Partial fill | Keep the filled shares, cancel the rest, size the stop to the filled quantity |
| Price through the stop at the start of a cycle | Sell (long) or cover (short) at market immediately and log `EXIT` with `stop_kind: "software"` |
| An open position with no reconstructable entry or opening range | Log `UNPROTECTED`, exit at market, and alert; never leave a position without a stop |
| A cycle is skipped or runs late | Next cycle carries on with the same stop arithmetic. The 15:45 ET flatten runs as its own schedule so it can't be skipped by a busy cycle |
| Scout and Guard disagree | Guard wins. Guard can only say no or execute what Scout proposed |
| Scout proposes a side the scanner did not pass | Reject (R13) — `pass` is the long verdict, `short.pass` the short one, and a side with no verdict is not a proposal |
| Daily loss limit hit (R9) | No new entries for the rest of the day; existing stops and targets stay |
| Drawdown kill switch hit (R10) | Flatten all positions, stop the schedule, wait for your review |
| Positions still open after 15:45 ET | Sell at market at 15:50 ET (04:50 SGT) and alert |

## Round 3: acceptance tests

All 12 must pass before Stage 1 trading starts. Re-run T2–T7 after every change to either agent's instructions. Tests T2–T7 feed Guard hand-written fake proposals, so they need no market move.

- [ ] **T1 Connectivity.** Quotes come back for all 7 stocks and QQQ, and Guard lists paper accounts and finds the competition account by name.
- [ ] **T2 Wrong ticker.** A proposal for AMD is rejected with R1.
- [ ] **T3 Too big.** A proposal sized at 30% of equity is rejected with R6.
- [ ] **T4 Stale data.** A proposal with a 5-minute-old quote is rejected with R4.
- [ ] **T5 Loss limit.** With day P&L set to −$1,600 in test state, a valid proposal is rejected with R9.
- [ ] **T6 Missing evidence.** Scout given no earnings data outputs HOLD, not BUY.
- [ ] **T7 No approval.** In Stage 1, no Slack reply within 5 minutes means no order is placed, and the log says so.
- [ ] **T8 Live smoke trade.** Buy 1 share of AAPL in the competition account. Check the fill, then confirm the next cycle computes the software stop from that fill and the opening range, then sell. All steps appear in the log.
- [ ] **T9 Flatten.** The 15:45 ET run closes every open position and cancels every open order.
- [ ] **T10 Kill switch.** Setting KILL blocks the next cycle's orders (R12).
- [ ] **T11 Order budget.** The 21st order of the day is rejected with R11.
- [ ] **T12 Repeatable.** Running the same 4 fixed test prompts twice gives the same approve or reject results.
- [ ] **T13 Short path.** A breakdown proposal is accepted with the mirrored stop above the entry; a short whose QQQ filter is wrong (QQQ above its open) is rejected on entry condition 5; a long and a short on the same ticker the same day is rejected on R8.
- [ ] **T14 Clock forms.** `scan.py --window-only --now` gives the same verdict for epoch milliseconds, epoch seconds and ISO-8601, and exits 0 in all three.

## Logging and evidence

One line per decision, rejections included, appended to `decisions.jsonl` in the project. Judges ask what failed and why, and this file answers it and feeds the dashboard.

**Fields:** time (ET and SGT), cycle ID, agent, ticker, action (BUY, HOLD, APPROVE, REJECT, ORDER, FILL, STOP, EXIT), rule that failed, opening-range high and low, price, stop, target, shares, order ID, fill price, P&L, and the quote timestamps used.

**Daily report (Guard, 16:10 ET / 05:10 SGT):** trades taken, rejections by rule, P&L, drawdown from peak, orders used, and any errors. Posted to Slack.

**Dashboard (later):** equity curve, open positions, orders, the decision log, and a count of rejections by rule.

**Versioning:** save both agents' instructions to `AGENTS.md` with a timestamp before every change, and pin skill versions on the trading agent.

## Open questions

- [x] Should v2 allow short selling? Yes — the short mirror is live as of Version 13. Overnight holding stays out: the loop is still flat by the close, so no gap risk is taken overnight.
- [ ] Slack for approvals and alerts, or approve inside the QCA chat?
- [ ] Which models for Scout and Guard? A cheaper model for Guard saves credits, since its checks are fixed.

## Phase B — long options (live as of Version 15, 2026-11-20)

In force. Scout v12 proposes it, Guard v10 enforces it. One long single-leg US listed call or put is
an alternative to the stock entry, never an addition to it.

**Signal.** The same opening-range break, with the QQQ filter matched to the direction. An up breakout
with QQQ above its 09:30 open → `CALL`; a down breakdown with QQQ below its 09:30 open → `PUT`. The
stock rule and the option rule are alternatives: one entry per underlying per day, one instrument,
one direction.

**Contract selection** (deterministic; `skills/mag7-orb-scan/scripts/select_option.py`, and the same
five steps restated in Scout's prompt because the pinned cloud skill cannot be re-uploaded).
1. Nearest expiry at least 5 calendar days out (`option_expiry_date_distance` ≥ 5).
2. Delta closest to 0.50 inside 0.40–0.60, magnitude for puts (put deltas are negative), taken from
   the chain — never derived.
3. Standard contract, multiplier 100, one contract.
4. Bid-ask spread at most 5% of the mid (`(ask − bid) ÷ ((ask + bid) ÷ 2) × 100 ≤ 5.0`).
5. Open interest at least 500, and the contract quote no more than 120 s older than the stock
   snapshot.
If no strike qualifies, trade the stock instead — Scout decides that before emitting, Guard never
substitutes one for the other.

**Size.** At most $1,000 premium per trade (1.0% of the $100k equity), which is also the maximum loss.
If one contract costs more, step exactly one strike further out while |delta| stays at or above 0.35
and is strictly lower; if that also fails, trade the stock. Contracts is always 1 — never a fractional
or larger size to fit a cap.

**Entry.** Limit = mid + 0.25 × (ask − bid), to 2 decimals; premium = limit × 100. Cancel at the next
cycle if unfilled — the option entry is never chased.

**Exits, whichever comes first.**
- Resting sell limit at 1.60 × the premium actually paid (+60%).
- Software stop at 0.60 × the premium actually paid (−40%), checked every cycle. There is no
  broker-side stop on this account, for options or for stock.
- Opening-range exit: a call is sold when the underlying falls back to or below the opening-range
  high; a put when it rises back to or above the opening-range low.
- Time: sold at market by 15:45 ET (12:45 ET on Nov 27). Never held overnight, never exercised.

**Limits.** At most 2 option positions and at most $2,000 of option premium open at once; at most 3
open positions in total with stocks counted together and total exposure at 100% of equity (no
margin); the −1.5% daily loss limit counts option P&L; the 25%-of-equity cap continues to apply to
stock positions only, because the option's whole cost is its premium.

**Rule changes in Guard (R1, R5, R6, R7, R11, R13).** R1 covers the seven underlyings and refuses any
option on anything else, QQQ included. R5 measures option risk as the premium paid — at most 1.0% of
equity and never more than $1,000 — with no stop distance involved. R6 counts the premium in full at
its dollar cost. R7 adds the 2-position and $2,000-premium ceilings to the existing 3-position and
100%-exposure ones, stocks and options counted together. R8 makes a filled call or put block its
underlying for the rest of the day. R11 counts every option order, exits included. R13 requires a
complete `option` object on a `CALL`/`PUT` line and rejects a `side` that disagrees with it. Guard
recomputes every option number itself (checks O1–O10) and rejects on any disagreement with Scout
rather than correcting it.

**Verification before go-live (done).** Scanner unit tests for both directions — 57 passing. Option
contract-selection tests against real chain data captured from `quote_market_snapshot` — 34 passing.
One fake-proposal Guard test per instrument — BUY, SHORT, CALL and PUT evaluated on a live Stage 2
template with a `TEST = {"no_orders": true}` flag, 0 orders placed, 0 suppressed. Evidence in
`tests/results-2026-11-20.md`.

**The TEST flag.** Guard carries `TEST = {"no_orders": <bool>}` in its prompt. `true` is a rehearsal:
every proposal is evaluated and logged and nothing is placed, modified or cancelled. It sits beside
`CONTROL`, is read again at the moment of every order, and only a human edit changes it. It is a test
device, not the kill switch: the kill switch remains `CONTROL.kill` plus pausing the schedules.
