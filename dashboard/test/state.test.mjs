import test from "node:test";
import assert from "node:assert/strict";

import { parseRun, runKind } from "../lib/parse.mjs";
import { buildState, mergeRuns } from "../lib/state.mjs";

function run({ at, source = "qca", text }) {
  const parse = parseRun(text);
  return {
    source,
    id: `${source}:${at}`,
    at,
    session_id: null,
    run_id: null,
    schedule_id: null,
    title: "",
    text,
    parse,
    kind: runKind(parse),
  };
}

const PREFLIGHT = run({ at: "2026-11-19T14:45:05Z", source: "slack", text: "PRE-FLIGHT OK" });
const QUIET = run({
  at: "2026-11-19T15:00:11Z",
  text: "QUIET CYCLE | cycle_id=2026-11-19T15:00:10Z | buys=0 | open_positions=0 | guard=not_called",
});
const BUY = run({
  at: "2026-11-19T16:00:08Z",
  text: [
    "STATUS | cycle_id=2026-11-19T16:00:02Z | buys=1 | open_positions=0 | guard=called",
    "ORDER T-20261119-AAPL-01 AAPL BUY 40 @ 231.12 | stop 228.20 | target 236.96 | order_id SO-9911",
    "FILL T-20261119-AAPL-01 AAPL 40 @ 231.08",
    "STOP AAPL 40 @ 228.20 | order_id SO-9912",
  ].join("\n"),
});
const REJECT = run({
  at: "2026-11-19T16:15:09Z",
  text: [
    "STATUS | cycle_id=2026-11-19T16:15:02Z | buys=0 | open_positions=1 | guard=called",
    "REJECT T-20261119-NVDA-01 NVDA R4 quote is stale (3m 12s old)",
  ].join("\n"),
});

function at(iso) {
  return new Date(iso);
}

test("preflight and timeline place quiet, buy and missed slots", () => {
  const s = buildState({
    liveRuns: [PREFLIGHT, QUIET, BUY],
    now: at("2026-11-19T16:05:00Z"),
  });

  assert.equal(s.preflight.state, "ok");
  assert.equal(s.preflight.source, "slack");

  const byTime = Object.fromEntries(s.timeline.map((t) => [t.et.slice(11, 16), t.state]));
  assert.equal(byTime["10:00"], "quiet");
  assert.equal(byTime["10:15"], "missed");
  assert.equal(byTime["11:00"], "proposal");
  assert.equal(byTime["11:15"], "pending");
});

test("positions carry entry, stop and target from orders, fills and stops", () => {
  const s = buildState({ liveRuns: [PREFLIGHT, QUIET, BUY], now: at("2026-11-19T16:05:00Z") });
  assert.equal(s.positions.length, 1);
  const p = s.positions[0];
  assert.equal(p.ticker, "AAPL");
  assert.equal(p.shares, 40);
  assert.equal(p.entry, 231.08);
  assert.equal(p.stop, 228.2);
  assert.equal(p.target, 236.96);
  assert.equal(p.ticket_id, "T-20261119-AAPL-01");
  assert.equal(s.counts.orders, 1);
  assert.equal(s.counts.fills, 1);
  assert.equal(s.counts.buys, 1);
});

test("an exit closes the position and books its P&L", () => {
  const EXIT = run({
    at: "2026-11-19T17:00:05Z",
    text: "EXIT AAPL 40 @ 236.90 | target reached | P&L 232.80",
  });
  const s = buildState({ liveRuns: [PREFLIGHT, BUY, EXIT], now: at("2026-11-19T17:05:00Z") });
  assert.equal(s.positions.length, 0);
  assert.equal(s.exits.length, 1);
  assert.equal(s.exits[0].pnl, 232.8);
  assert.equal(s.pnl.realised, 232.8);
});

test("rejections are counted by rule, unknown rules land in other", () => {
  const s = buildState({ liveRuns: [PREFLIGHT, BUY, REJECT], now: at("2026-11-19T16:20:00Z") });
  assert.equal(s.rejections.total, 1);
  assert.equal(s.rejections.byRule.R4, 1);
  assert.equal(s.rejections.byRule.R1, 0);
  assert.equal(s.rejections.byRule.other, 0);
});

test("stale only during market hours and only after 20 quiet minutes", () => {
  const quietNow = buildState({ liveRuns: [BUY], now: at("2026-11-19T16:25:00Z") });
  assert.equal(quietNow.stale, true);
  assert.equal(quietNow.minutes_since_last_run, 25);

  const freshNow = buildState({ liveRuns: [BUY], now: at("2026-11-19T16:10:00Z") });
  assert.equal(freshNow.stale, false);

  const afterHours = buildState({ liveRuns: [BUY], now: at("2026-11-19T23:00:00Z") });
  assert.equal(afterHours.market_hours, false);
  assert.equal(afterHours.stale, false);
});

test("the same run seen through QCA and Slack collapses into one with both sources", () => {
  const viaSlack = { ...QUIET, source: "slack", at: "2026-11-19T15:00:19Z" };
  const merged = mergeRuns([QUIET, viaSlack]);
  assert.equal(merged.length, 1);
  assert.deepEqual([...merged[0].sources].sort(), ["qca", "slack"]);

  const s = buildState({ liveRuns: [QUIET, viaSlack], now: at("2026-11-19T15:05:00Z") });
  assert.equal(s.sources.live, "qca+slack");
  assert.equal(s.counts.runs, 1);
});

test("slack timestamps are rounded to the slot they belong to", () => {
  const viaSlack = {
    ...QUIET,
    source: "slack",
    at: "2026-11-19T15:00:47Z",
    text: "QUIET CYCLE | cycle_id=2026-11-19T15:00:40Z | buys=0 | open_positions=0 | guard=not_called",
  };
  const s = buildState({ liveRuns: [viaSlack], now: at("2026-11-19T15:04:00Z") });
  const slot = s.timeline.find((t) => t.et.slice(11, 16) === "10:00");
  assert.equal(slot.state, "quiet");
});

test("test runs are counted separately and never enter live panels", () => {
  const old = run({
    at: "2026-11-18T23:39:00Z",
    source: "slack",
    text: "QUIET CYCLE | cycle_id=2026-11-18T23:39:00Z | buys=0 | open_positions=0 | guard=not_called",
  });
  const s = buildState({ liveRuns: [PREFLIGHT], testRuns: [old], now: at("2026-11-19T15:00:00Z") });
  assert.equal(s.test.count, 1);
  assert.equal(s.counts.runs, 1);
  assert.equal(s.timeline.some((t) => t.et.startsWith("2026-11-18")), false);
});

test("pre-flight after its own day does not stay red forever", () => {
  const s = buildState({ liveRuns: [], now: at("2026-11-20T16:00:00Z") });
  assert.equal(s.preflight.state, "n/a");
});

test("a guard error marks the slot as an error", () => {
  const err = run({
    at: "2026-11-19T15:30:05Z",
    text: "STATUS | cycle_id=2026-11-19T15:30:00Z | buys=0 | open_positions=0 | guard=error\nERROR coordinator relay | guard thread timed out",
  });
  const s = buildState({ liveRuns: [err], now: at("2026-11-19T15:31:00Z") });
  const slot = s.timeline.find((t) => t.et.slice(11, 16) === "10:30");
  assert.equal(slot.state, "error");
  assert.equal(s.errors.length, 2); // the ERROR line plus the guard=error summary
});

const AAPL_REJECTED = run({
  at: "2026-11-19T18:15:08.434Z",
  source: "slack",
  text: [
    "NOTIFY REJECT 2026-11-19T18:15:25Z AAPL R4 quote_ts 18:15:25Z is 5m34s old vs market clock 18:20:59Z (>2min); price 348.54 back above ORL 348.46; skew_flag true",
    "AAPL SHORT proposal: REJECTED under R4. Proposal quote_ts 18:15:25Z is 5m34s old vs market clock 18:20:59Z (>2min limit). Corroboration: live AAPL last 348.54 is back ABOVE ORL 348.46. No order placed.",
    "STATUS | cycle_id=2026-11-19T18:15:25Z | entries=1 | open_positions=0 | guard=called",
  ].join("\n"),
});
const TSLA_REJECTED = run({
  at: "2026-11-19T19:00:18.049Z",
  source: "slack",
  text: [
    "Guard cycle complete. TSLA SHORT stock proposal REJECTED under entry checklist item 4: chase limit breached — Scout's quote 376.855 was 2.16% below ORL 385.19 and my live snapshot 375.60 is 2.49% below, both past the 1.0% max; Scout's own short_reason confirms quote_last >= ORL x 0.99 is FALSE. No orders placed. NOTIFY: REJECT 2026-11-19T19:00:43Z TSLA entry-checklist-4 price 2.16-2.49% below ORL 385.19, past the 1.0% chase limit. Logged: 7 lines appended. Orders used today: 0/20.",
    "STATUS | cycle_id=2026-11-19T19:00:43Z | entries=1 | open_positions=0 | guard=called",
  ].join("\n"),
});
const DAILY_REPORT = run({
  at: "2026-11-19T21:10:09.130Z",
  text: "Rejections: none recorded (earlier logs unavailable). Equity $100,000. P&L: stock $0.00, option $0.00, day total $0.00. Orders used: 0 of 20. Open positions 0; open orders 0.\nSTATUS | run=daily_report | guard=called",
});

function summaries(liveRuns) {
  return buildState({ liveRuns, now: at("2026-11-20T23:00:00Z") });
}

test("historical shorts show Guard evidence without inventing Scout limits or reasons", () => {
  const s = summaries([AAPL_REJECTED, TSLA_REJECTED]);
  assert.equal(s.counts.buys, 2);
  assert.equal(s.counts.orders, 0);
  assert.equal(s.counts.fills, 0);
  assert.equal(s.positions.length, 0);
  assert.equal(s.rejections.total, 2);
  const cards = s.extra_runs.flatMap((r) => r.summary.proposals);
  const aapl = cards.find((p) => p.ticker === "AAPL");
  assert.equal(aapl.side, "SHORT");
  assert.equal(aapl.guard.outcome, "Rejected");
  assert.match(aapl.guard.reason, /5m34s old/);
  assert.match(aapl.guard.reason, /opening-range low/);
  assert.equal(aapl.proposed_limit, null);
  assert.match(aapl.scout_reason, /not included/);
  assert.equal(aapl.prices.find((p) => p.label === "Guard live stock quote").value, 348.54);
  const tsla = cards.find((p) => p.ticker === "TSLA");
  assert.equal(tsla.prices.find((p) => p.label.startsWith("Scout stock quote")).value, 376.855);
  assert.equal(tsla.prices.find((p) => p.label === "Guard live stock quote").value, 375.6);
  assert.match(tsla.guard.reason, /chase limit/);
  assert.doesNotMatch(tsla.guard.reason, /Logged:/);
  assert.equal(tsla.at_et, "2026-11-19 14:00:18 ET");
});

test("daily report rolls up same-day cycle decisions even when its own logs missed them", () => {
  const previous = { ...BUY, at: "2026-11-18T16:00:08Z" };
  const nextDay = { ...BUY, at: "2026-11-20T16:00:08Z" };
  const s = summaries([previous, AAPL_REJECTED, { ...AAPL_REJECTED, source: "qca" }, TSLA_REJECTED, DAILY_REPORT, nextDay]);
  const report = s.extra_runs.find((r) => r.kind === "report");
  assert.deepEqual(report.summary.proposals.map((p) => p.ticker), ["AAPL", "TSLA"]);
  assert.match(report.summary.notes[0], /2 entry proposal.*2 rejection/);
  assert.equal(report.summary.proposals[0].source, "qca+slack");
  assert.ok(report.summary.notes.includes("Broker order count reported for the day: 0."));
  assert.ok(report.summary.notes.includes("Reported day profit/loss: $0."));
  assert.ok(report.summary.notes.includes("Open positions reported: 0."));
  assert.ok(report.summary.notes.includes("Open orders reported: 0."));
  assert.match(report.text, /none recorded/);
  assert.match(report.summary.overview, /available messages/);
});

test("daily report without cycle history reports unknown instead of zero proposals", () => {
  const report = summaries([DAILY_REPORT]).extra_runs[0];
  assert.match(report.summary.notes[0], /unknown, not zero/);
  assert.doesNotMatch(report.summary.notes[0], /^0 entry/);
});

test("proposals retain stock and option prices, reasons, and explicit decisions", () => {
  for (const side of ["BUY", "SHORT", "CALL", "PUT"]) {
    const isOption = side === "CALL" || side === "PUT";
    const proposal = {
      agent: "Scout", ticker: "NVDA", side, reason: "Closed candle beyond ORH; QQQ filter passed.",
      limit_price: isOption ? null : 200, stop_price: isOption ? null : 197, target_price: isOption ? null : 206,
      or_high: 199, or_low: 196,
      option: isOption ? { code: `US.NVDA261127${side === "CALL" ? "C" : "P"}200000`, contracts: 1, limit: 5.25, premium: 525, bid: 5, ask: 5.2 } : null,
    };
    const cycle = run({ at: "2026-11-19T16:00:00Z", text: `${JSON.stringify(proposal)}\nAPPROVE ticket NVDA All risk and entry checks passed\nSTATUS | cycle_id=2026-11-19T16:00:00Z | entries=1 | open_positions=0 | guard=called` });
    const card = summaries([cycle]).extra_runs[0].summary.proposals[0];
    assert.equal(card.side, side);
    assert.equal(card.proposed_limit, isOption ? 5.25 : 200);
    assert.equal(card.guard.outcome, "Accepted");
    assert.equal(card.guard.reason, "All risk and entry checks passed");
    assert.match(card.scout_reason, /opening-range high/);
    assert.match(card.execution, /No order or fill confirmation/);
    assert.equal(card.contract, proposal.option?.code || null);
  }
});

test("a proposal is not an approval, and an order is not a fill", () => {
  const text = JSON.stringify({ agent: "Scout", ticker: "AAPL", side: "BUY", limit_price: 231.12, reason: "Breakout confirmed" });
  const proposed = run({ at: "2026-11-19T16:00:08Z", text: `${text}\nSTATUS | cycle_id=2026-11-19T16:00:02Z | entries=1 | open_positions=0 | guard=called` });
  const card = summaries([proposed]).extra_runs[0].summary.proposals[0];
  assert.equal(card.guard.outcome, "Decision not reported");
  assert.match(card.guard.reason, /proposal alone is not approval/);
  const ordered = run({ at: BUY.at, text: BUY.text.split("\n").slice(0, 2).join("\n") });
  const state = summaries([ordered]);
  assert.equal(state.positions.length, 0);
  assert.match(state.extra_runs[0].summary.proposals[0].execution, /submitted; no fill/);
  const filled = summaries([BUY]);
  assert.equal(filled.extra_runs[0].summary.proposals[0].execution, "40 shares filled.");
});

test("quiet explains HOLD, but a position-management cycle is review, not quiet", () => {
  const quiet = run({ at: QUIET.at, text: `${JSON.stringify({ agent: "Scout", ticker: "AAPL", side: "HOLD", reason: "Quote unavailable" })}\n${QUIET.text}` });
  const s = buildState({ liveRuns: [quiet, REJECT], now: at("2026-11-19T16:20:00Z") });
  const summary = s.extra_runs.find((r) => r.at === at(quiet.at).toISOString()).summary;
  assert.match(summary.overview, /Guard was not called/);
  assert.match(summary.overview, /missing data/);
  assert.match(summary.overview, /not independent verification/);
  assert.doesNotMatch(summary.overview, /Scout reported HOLD for all seven/);
  assert.equal(summary.holds[0].scout_reason, "Quote unavailable");
  assert.equal(summary.holds[0].guard.outcome, "No entry proposed");
  assert.equal(s.counts.quiet, 1);
  assert.equal(s.timeline.find((t) => t.et.slice(11, 16) === "11:15").state, "review");
});

test("explicit narrative rejection is summarized without a NOTIFY line", () => {
  const cycle = run({ at: BUY.at, text: "NVDA CALL proposal: REJECTED because the contract quote was stale.\nSTATUS | cycle_id=2026-11-19T16:00:02Z | entries=1 | open_positions=0 | guard=called" });
  const card = summaries([cycle]).extra_runs[0].summary.proposals[0];
  assert.equal(card.ticker, "NVDA");
  assert.equal(card.side, "CALL");
  assert.equal(card.guard.outcome, "Rejected");
  assert.match(card.guard.reason, /stale/);
});

test("missing proposal details are disclosed and empty states remain valid", () => {
  const cycle = run({ at: BUY.at, text: "STATUS | cycle_id=2026-11-19T16:00:02Z | entries=2 | open_positions=0 | guard=called" });
  const summary = summaries([cycle]).extra_runs[0].summary;
  assert.equal(summary.proposals.length, 0);
  assert.match(summary.notes[0], /2 proposal.*no stock-level details/);
  assert.deepEqual(summaries([]).extra_runs, []);
});
