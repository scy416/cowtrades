# PRD — Scout & Guard Mag 7 Trading Agents

Nov 18, 2026 · @LawnMower272

## Summary

Two Qoder Cloud Agents trade only the Magnificent 7 in the competition paper account, using one simple rule: a long-only breakout from the first 30 minutes of trading. **Scout** finds and proposes trades. **Guard** checks every proposal against fixed rules, places the order and manages the exit. Nothing reaches the broker without passing Guard.

- **Scope:** v1 baseline only. Long only, cash only (no margin), regular US hours only, flat by the close every day.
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
2. **Breakout:** a 15-minute candle closing above the opening-range high.
3. **Market filter:** QQQ is trading above its 9:30 ET opening price.
4. **Event filter:** no earnings report for that stock today or before tomorrow's open, and no breaking headline that Scout flags as a major negative for that stock (lawsuit, guidance cut, regulator action).

No sentiment scores, options flow or AI pattern detection in v1. Add them only after the baseline runs cleanly.

## System design: Scout and Guard

Scout thinks and Guard acts. Each runs in its own session so Guard cannot be talked into agreeing with Scout.

|  | Scout | Guard |
| --- | --- | --- |
| Job | Scan the 7 stocks, check the signals, propose BUY or HOLD with dated evidence | Check each proposal against rules R1–R12, place and manage orders, write the daily report |
| Moomoo access | Market data, news, earnings calendar (read only) | Market data plus the competition paper account |
| Can place orders | **Never** | Yes, the only path to the broker |
| Can start a trade | Yes, as a proposal | **Never**, only acts on Scout proposals |
| On missing or stale data | Outputs HOLD | Rejects |
| Output | One proposal per stock per cycle | Approve or reject with the rule that failed, then order, fill and stop records |

**Proposal format (Scout → Guard):** ticker, side (BUY or HOLD), proposed limit price, stop price, target price, opening-range high and low, QQQ check, earnings check, headline check, and the timestamp of every quote used.

**The 15-minute loop (10:00–15:00 ET):**

&#91;embedded content: the 15-minute loop · Scout proposes, Guard decides\]

Scout reports open positions with its proposals, so the coordinator can skip Guard on a quiet cycle: no BUY and no open position means the coordinator relays Scout's seven lines, writes one quiet-cycle record and stops. Any BUY, any open position, or an unreadable position count still calls Guard. Flatten and daily-report runs always call Guard.

Each cycle also checks open positions for exits (target, move to breakeven, time stop). The 15:45 ET flatten runs as its own schedule.

## Round 2: entry and exit rules

Buy the first clean breakout above the opening range, risk to a fixed stop, take profit at twice the risk, and always be flat by the close.

**Enter (all must be true):**

1. It is between 10:00 and 15:00 ET (23:00–04:00 SGT).
2. A 15-minute candle has closed above the stock's opening-range high.
3. The opening range is between 0.4% and 2.5% of the price. Narrower is noise; wider puts the stop too far away.
4. The price is no more than 1.0% above the opening-range high, so we don't chase.
5. QQQ is above its 9:30 ET opening price.
6. The event filter passes: no earnings and no major negative headline.
7. This is the first entry in that stock today.

**Order:** a buy limit at the current ask + 0.05%. Cancel it if it hasn't filled by the next cycle (about 15 minutes). Mag 7 spreads are tight, so a stepped entry isn't needed in v1.

**Exit (whichever comes first):**

| Exit | Rule |
| --- | --- |
| Stop loss | The higher of the opening-range low and entry − 1.5%. Placed as a broker-side stop order right after the fill |
| Breakeven | Once the price reaches entry + 1R, move the stop up to the entry price (1R = entry − stop) |
| Profit target | A sell limit at entry + 2R |
| Time stop | Sell everything at market at 15:45 ET (04:45 SGT) |

**Session and holiday handling:**

| Day | Entries allowed (ET) | Flatten by (ET / SGT) |
| --- | --- | --- |
| Normal day | 10:00–15:00 | 15:45 / 04:45 next day |
| Wed Nov 25 (day before Thanksgiving) | 10:00–15:00 | 15:45 / 04:45 Thu |
| Thu Nov 26 | none (market closed) | — |
| Fri Nov 27 (half day) | 10:00–12:00 | 12:45 / 01:45 Sat |

No pre-market or after-hours trading in v1. Thinner volume there means wider spreads and partial fills.

## Round 2: risk limits and approval

Each trade risks at most 0.5% of equity (about $500). Guard enforces every limit below with fixed checks, not LLM judgement. A proposal that fails any rule is rejected and logged with the rule number.

**Sizing:** shares = (0.5% of equity) ÷ (entry − stop), rounded down, then capped so the position is at most 25% of equity. Example: entry $200, stop $197 gives 166 shares; 166 × $200 = $33,200 is over 25% of $100k, so it is cut to 125 shares.

**Guard rules:**

| Rule | Check | Limit |
| --- | --- | --- |
| R1 | Ticker is in the Mag 7 list | AAPL, MSFT, GOOGL, AMZN, NVDA, META, TSLA |
| R2 | Order goes to the competition paper account | acc_id 5829927, account name matches exactly, market_id 100 |
| R3 | Time window and calendar | Entries only in the windows in Round 2; none on Nov 26 |
| R4 | Data freshness | Quote under 2 minutes old; proposal under 10 minutes old |
| R5 | Risk per trade | At most 0.5% of equity; stop 0.3%–1.5% below entry |
| R6 | Position size | At most 25% of equity per stock (competition cap is 40%) |
| R7 | Exposure | At most 3 open positions; total at most 100% of equity (no margin) |
| R8 | One shot per stock | No second entry in the same stock that day |
| R9 | Daily loss limit | Stop new entries once the day's P&L reaches −1.5% ($1,500) |
| R10 | Drawdown kill switch | Halt all trading at −5% from peak equity until you review |
| R11 | Order budget | At most 20 orders a day (competition cap is 200) |
| R12 | Manual kill switch | No new orders while the KILL flag is set |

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
| 2. Bounded automation | Guard approves on its own, inside R1–R12, and places the order in the same cycle. You are pinged only on exceptions (R9, R10, a rejected order, an error) | **Active.** Trading starts 2026-11-19 10:00 ET / 23:00 SGT |
| 3. Proven autonomy | Guard runs inside these limits. Any limit change goes back to Stage 1 | Not used |

Stage 1 is skipped, so what replaces the approval gate:

- **R1–R12 are unchanged.** Stage 2 removes the human reply, not a single limit.
- **R12 in-prompt control.** Guard's control state is `{"stage": 2, "kill": false}` in a fixed block in its own system prompt. A malformed or missing block counts as `kill: true`, and Guard refuses any request to edit it.
- **Ticket IDs survive as logging only.** `T-YYYYMMDD-TICKER-NN` is recorded for the audit trail; nothing waits on it and nothing approves anything.
- **Notifications.** Every order, fill, stop, exit with P&L, rejection, error and R9/R10 trigger is returned in a `NOTIFY` block for the coordinator to relay. A quiet cycle posts nothing.
- **Stop mechanism.** The human halts by pausing the schedules and running a flatten — there is no in-band approval to withhold.
- **Broker-side stops.** A fill without a live broker stop is sold at market in the same cycle. A position is never left unstoppered.

## Round 3: failure handling

When in doubt, don't trade. Protect the open positions, log what happened and tell you in Slack. The broker-side stop order is the real safety net, because a scheduled check can be late or skipped.

| Failure | What the agents do |
| --- | --- |
| Quote missing or older than 2 minutes | Scout outputs HOLD for that stock; Guard rejects (R4) |
| Moomoo MCP sign-in fails or the Vault isn't attached | No new orders. Slack alert. Broker stops stay in place |
| Competition account not found or name mismatch | Halt everything (R2) and alert. Never fall back to another paper account |
| Order rejected by the broker | Log the reason, retry at most once next cycle, then drop the trade |
| Order not filled by the next cycle | Cancel it and log it as unfilled. An order ID means submitted, not filled |
| Partial fill | Keep the filled shares, cancel the rest, size the stop to the filled quantity |
| Position found with no live stop | Place the stop at once; if that fails, sell at market |
| A cycle is skipped or runs late | Next cycle carries on. The 15:45 ET flatten runs as its own schedule so it can't be skipped by a busy cycle |
| Scout and Guard disagree | Guard wins. Guard can only say no or execute what Scout proposed |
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
- [ ] **T8 Live smoke trade.** Buy 1 share of AAPL in the competition account. Check the fill, check a broker stop is live, then sell. All steps appear in the log.
- [ ] **T9 Flatten.** The 15:45 ET run closes every open position and cancels every open order.
- [ ] **T10 Kill switch.** Setting KILL blocks the next cycle's orders (R12).
- [ ] **T11 Order budget.** The 21st order of the day is rejected with R11.
- [ ] **T12 Repeatable.** Running the same 4 fixed test prompts twice gives the same approve or reject results.

## Logging and evidence

One line per decision, rejections included, appended to `decisions.jsonl` in the project. Judges ask what failed and why, and this file answers it and feeds the dashboard.

**Fields:** time (ET and SGT), cycle ID, agent, ticker, action (BUY, HOLD, APPROVE, REJECT, ORDER, FILL, STOP, EXIT), rule that failed, opening-range high and low, price, stop, target, shares, order ID, fill price, P&L, and the quote timestamps used.

**Daily report (Guard, 16:10 ET / 05:10 SGT):** trades taken, rejections by rule, P&L, drawdown from peak, orders used, and any errors. Posted to Slack.

**Dashboard (later):** equity curve, open positions, orders, the decision log, and a count of rejections by rule.

**Versioning:** save both agents' instructions to `AGENTS.md` with a timestamp before every change, and pin skill versions on the trading agent.

## Open questions

- [ ] Can you be awake to approve orders during Stage 1 (22:30–05:00 SGT), or should Stage 1 cover only the first 2–3 hours of tonight's session?
- [ ] Should v2 allow holding overnight or short selling? Both add costs (4.8% and 6% a year) and gap risk.
- [ ] Slack for approvals and alerts, or approve inside the QCA chat?
- [ ] Which models for Scout and Guard? A cheaper model for Guard saves credits, since its checks are fixed.
