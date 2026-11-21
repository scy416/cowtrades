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

test("live embedded pre-flight success renders OK without a failure error", () => {
  const preflight = run({
    at: "2026-11-20T14:45:14.134Z",
    source: "slack",
    text: "Pre-flight complete (read-only, no orders). Result: PRE-FLIGHT OK.\nSTATUS | run=preflight | guard=called",
  });
  const s = buildState({ liveRuns: [preflight], now: at("2026-11-20T15:00:00Z") });
  assert.equal(s.preflight.state, "ok");
  assert.equal(s.preflight.source, "slack");
  assert.equal(s.preflight.at_sgt, "2026-11-20 22:45:14 SGT");
  assert.equal(s.errors.length, 0);
});

test("explicit pre-flight failure remains failed with its reason", () => {
  const preflight = run({
    at: "2026-11-20T14:45:14Z",
    text: "Pre-flight complete. Result: PRE-FLIGHT FAILED: account name mismatch\nSTATUS | run=preflight | guard=called",
  });
  const s = buildState({ liveRuns: [preflight], now: at("2026-11-20T15:00:00Z") });
  assert.equal(s.preflight.state, "failed");
  assert.equal(s.preflight.reason, "account name mismatch");
  assert.equal(s.errors[0].type, "PRE-FLIGHT");
  assert.equal(s.errors[0].detail, "account name mismatch");
});

test("latest status-only pre-flight is unknown rather than failed or old success", () => {
  const preflight = run({ at: "2026-11-20T14:45:14Z", text: "STATUS | run=preflight | guard=called" });
  const s = buildState({ liveRuns: [PREFLIGHT, preflight], now: at("2026-11-20T15:00:00Z") });
  assert.equal(s.preflight.state, "unknown");
  assert.equal(s.preflight.reason, "Pre-flight result not reported.");
  assert.equal(s.errors.length, 0);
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

// --- live 2026-11-20: the TSLA short that the panel lost --------------------
// Verbatim Guard lines. The 15:45 entry order says "SHORT", which the old
// ORDER grammar (BUY|SELL only) rejected, so TSLA never entered the book.
const TSLA_ENTRY = run({
  at: "2026-11-20T15:45:52Z",
  text: [
    "Guard cycle 2026-11-20T15:45:52Z complete. CONTROL stage=2 kill=false; TEST no_orders=false (live).",
    "State rebuilt from broker on acc 5829927: equity $100,000, 0 positions, 0 open orders, 0 orders today.",
    "TSLA SHORT proposal PASSED all rules and the entry checklist on my own re-derivation. Sold limit 364.02, FILLED 68 @ 364.06 (order 3412158, ticket T-20261120-TSLA-01). Software stop 369.48.",
    "NOTIFY",
    "ORDER T-20261120-TSLA-01 TSLA SHORT 68 @ 364.02 | stop 369.48 (software) | target 353.10 | order_id 3412158",
    "STATUS | cycle_id=2026-11-20T15:45:52Z | entries=1 | open_positions=0 | guard=called",
  ].join("\n"),
});
const BROKER_1600 = run({
  at: "2026-11-20T16:00:34Z",
  text: [
    "Guard cycle 2026-11-20T16:00:34Z (ERROR run) complete.",
    "NOTIFY lines:",
    "ERROR invalid Scout output (coordinator-flagged) | no new entries this cycle; state rebuilt, open-position management executed",
    "REJECT 2026-11-20T16:00:34Z AAPL R13 malformed payload; Scout proposed SHORT while its own headline_check.pass=false",
    "ORDER T-20261120-TSLA-02 TSLA BUY 68 @ 353.14 (buy-to-cover resting target, entry-2R) | software stop 369.52 | order_id 3412292",
    "Management results:",
    "- Positions: 1 stock (TSLA short 68 @ 364.06, fill 3412158 rebuilt from broker), 0 options.",
    "STATUS | cycle_id=unknown | entries=unknown | open_positions=unknown | guard=called",
  ].join("\n"),
});
const CANCEL_ERROR_1615 = run({
  at: "2026-11-20T16:15:18Z",
  text: [
    "4. Disclosed operational error: I cancelled the resting TSLA target order 3412292 in error; re-placed at identical level 353.14 (order 3412522).",
    "NOTIFY",
    "ORDER T-20261120-TSLA-03 TSLA BUY 68 @ 353.14 | resting target re-placed | software stop 369.52 | order_id 3412522",
    "ERROR TSLA target order 3412292 cancelled in error by Guard | re-placed same cycle at identical level as 3412522; cancel counted in R11 budget (6/20)",
    "STATUS | cycle_id=2026-11-20T16:15:18Z | entries=2 | open_positions=1 | guard=called",
  ].join("\n"),
});

test("(b) the 10:45 ET TSLA short is a parse gap, not a discarded cycle", () => {
  // The cycle was ingested and its ORDER line exists; the old grammar dropped it.
  const order = TSLA_ENTRY.parse.notify.find((n) => n.type === "ORDER");
  assert.equal(order.ticker, "TSLA");
  assert.equal(order.side, "SHORT");
  assert.equal(order.shares, 68);
  assert.equal(order.order_id, "3412158");

  const s = buildState({ liveRuns: [TSLA_ENTRY, BROKER_1600], now: at("2026-11-20T16:05:00Z") });
  const tsla = s.positions.find((p) => p.ticker === "TSLA");
  assert.ok(tsla, "TSLA must be on the positions panel");
  assert.equal(tsla.shares, 68);
  assert.equal(tsla.entry, 364.06);
  assert.equal(tsla.target, 353.14, "target follows the resting buy-to-cover order, not the entry order");
  assert.equal(s.positions_source.kind, "guard_broker_list");
  assert.equal(s.timeline.find((t) => t.et.slice(11, 16) === "10:45").state, "proposal");
});

test("the target is the resting order at the broker: TSLA 3412522 @ 353.14", () => {
  // The entry order carried target 353.10; 3412292 was cancelled in error and
  // 3412522 was re-placed at 353.14. The live target is the resting order.
  const s = buildState({ liveRuns: [TSLA_ENTRY, BROKER_1600, CANCEL_ERROR_1615], now: at("2026-11-20T16:20:00Z") });
  const tsla = s.positions.find((p) => p.ticker === "TSLA");
  assert.equal(tsla.target, 353.14);
  assert.equal(tsla.target_order_id, "3412522");
  assert.equal(tsla.stop, 369.52);
  assert.notEqual(tsla.target, 353.1);
});

test("the mirror holds for a long: a resting sell limit becomes the target", () => {
  const long = run({
    at: "2026-11-19T16:00:08Z",
    text: [
      "ORDER T-20261119-AAPL-01 AAPL BUY 40 @ 231.12 | stop 228.20 | target 236.96 | order_id SO-9911",
      "FILL T-20261119-AAPL-01 AAPL 40 @ 231.08",
      "ORDER T-20261119-AAPL-02 AAPL SELL 40 @ 236.50 | target re-placed | order_id SO-9930",
    ].join("\n"),
  });
  const s = buildState({ liveRuns: [long], now: at("2026-11-19T16:20:00Z") });
  const aapl = s.positions.find((p) => p.ticker === "AAPL");
  assert.equal(aapl.target, 236.5);
  assert.equal(aapl.target_order_id, "SO-9930");
  assert.equal(aapl.stop, 228.2, "a target re-place without a stop keeps the entry stop");
});

test("(a) a cancelled target order is never parsed as a position close", () => {
  const s = buildState({ liveRuns: [TSLA_ENTRY, BROKER_1600, CANCEL_ERROR_1615], now: at("2026-11-20T16:20:00Z") });
  const tsla = s.positions.find((p) => p.ticker === "TSLA");
  assert.ok(tsla, "cancelling a target must leave the position open");
  assert.equal(tsla.shares, 68);
  assert.equal(s.exits.length, 0);
  assert.ok(s.errors.some((e) => /cancelled in error/.test(`${e.what || ""} ${e.detail || ""}`)));
});

test("(c) a cycle_id=unknown run cannot wipe another ticker's position", () => {
  const s = buildState({ liveRuns: [TSLA_ENTRY, BROKER_1600], now: at("2026-11-20T16:05:00Z") });
  assert.equal(s.positions.length, 1);
  assert.equal(s.positions[0].ticker, "TSLA");
  assert.equal(s.positions[0].shares, 68);
  assert.equal(s.positions_source.at, "2026-11-20T16:00:34.000Z");
});

test("(d) Guard's latest broker rebuild is the truth, and a count-only line cannot clear it", () => {
  const countOnly = run({
    at: "2026-11-20T16:45:39Z",
    text: "State rebuilt: equity $100,746.78, day P&L +$746.78, orders 5/20, 2 open stock shorts (AAPL 72 @347.935, TSLA 68 @364.06), 0 options\nSTATUS | cycle_id=2026-11-20T16:45:39Z | entries=2 | open_positions=2 | guard=called",
  });
  const noNames = run({
    at: "2026-11-20T17:00:39Z",
    text: "State rebuilt: equity $100,700.10, orders today 5/20, positions 2/3 stocks + 0 options\nSTATUS | cycle_id=2026-11-20T17:00:39Z | entries=0 | open_positions=2 | guard=called",
  });
  const s = buildState({ liveRuns: [TSLA_ENTRY, BROKER_1600, CANCEL_ERROR_1615, countOnly, noNames], now: at("2026-11-20T17:05:00Z") });
  assert.deepEqual(s.positions.map((p) => [p.ticker, p.shares, p.entry]), [
    ["AAPL", 72, 347.935],
    ["TSLA", 68, 364.06],
  ]);
  assert.equal(s.positions_source.at, "2026-11-20T16:45:39.000Z");
  assert.equal(s.positions.every((p) => p.basis === "guard-broker-list"), true);
  // TSLA is on the panel even though no FILL line ever mentioned it, and the
  // broker rebuild's "fill 3412158" infers the entry fill once, at 16:00:34Z.
  assert.equal(s.counts.fills, 1);
  assert.deepEqual(
    [s.fills[0].order_id, s.fills[0].ticker, s.fills[0].shares, s.fills[0].price, s.fills[0].at],
    ["3412158", "TSLA", 68, 364.06, "2026-11-20T16:00:34.000Z"],
  );
});

test("an authoritative empty broker list (flatten) clears the panel", () => {
  const flat = run({
    at: "2026-11-20T20:45:20Z",
    text: "Flatten complete. Sold AAPL 72 and TSLA 68 at market, cancelled both resting targets.\nOpen positions 0; open orders 0.\nSTATUS | run=flatten | guard=called",
  });
  const s = buildState({ liveRuns: [TSLA_ENTRY, BROKER_1600, flat], now: at("2026-11-20T20:50:00Z") });
  assert.equal(s.positions.length, 0);
  assert.equal(s.positions_source.kind, "guard_broker_list");
  assert.equal(s.positions_source.count, 0);
});

test("missing proposal details are disclosed and empty states remain valid", () => {
  const cycle = run({ at: BUY.at, text: "STATUS | cycle_id=2026-11-19T16:00:02Z | entries=2 | open_positions=0 | guard=called" });
  const summary = summaries([cycle]).extra_runs[0].summary;
  assert.equal(summary.proposals.length, 0);
  assert.match(summary.notes[0], /2 proposal.*no stock-level details/);
  assert.deepEqual(summaries([]).extra_runs, []);
});

// --- the 2026-11-20 duplicate fill ------------------------------------------
// The same AAPL fill arrived twice: once in the Coordinator's own message and
// once as the Slack relay nine seconds later. The texts are not byte-identical,
// so a text hash counted one fill as two.
const AAPL_FILL_TEXT = [
  "NOTIFY",
  "FILL T-20261120-AAPL-01 AAPL 72 @ 347.94",
  "STATUS | cycle_id=2026-11-20T16:15:00Z | entries=1 | open_positions=2 | guard=called",
].join("\n");
const AAPL_FILL_QCA = run({ at: "2026-11-20T16:15:00Z", text: AAPL_FILL_TEXT });
const AAPL_FILL_SLACK = run({ at: "2026-11-20T16:15:09Z", source: "slack", text: `${AAPL_FILL_TEXT}\nLogged: 6 lines appended.` });

test("one fill relayed by QCA and Slack is one fill, not two", () => {
  const s = buildState({ liveRuns: [AAPL_FILL_QCA, AAPL_FILL_SLACK], now: at("2026-11-20T16:20:00Z") });
  assert.equal(s.fills.length, 1);
  assert.equal(s.fills[0].price, 347.94);
  assert.equal(s.fills[0].sources, "qca+slack");
  assert.equal(s.counts.fills, 1);
  assert.equal(s.counts.runs, 1);
  assert.equal(s.counts.buys, 1);
});

test("the same rule de-duplicates orders, rejections and errors", () => {
  const text = [
    "NOTIFY",
    "ORDER T-20261120-AAPL-01 AAPL SHORT 72 @ 347.95 | stop 353.15 | target 337.50 | order_id 3412501",
    "REJECT T-20261120-MSFT-01 MSFT R8 already entered MSFT today",
    "ERROR AAPL resting target missing | re-placed",
    "STATUS | cycle_id=2026-11-20T16:15:00Z | entries=2 | open_positions=1 | guard=called",
  ].join("\n");
  const s = buildState({
    liveRuns: [
      run({ at: "2026-11-20T16:15:00Z", text }),
      run({ at: "2026-11-20T16:15:09Z", source: "slack", text }),
    ],
    now: at("2026-11-20T16:20:00Z"),
  });
  assert.equal(s.orders.length, 1);
  assert.equal(s.rejections.total, 1);
  assert.equal(s.errors.length, 1);
});

// --- a cycle still in flight ------------------------------------------------
const RUNNING_SESSION = { id: "sess_running", created_at: "2026-11-20T17:45:01Z", status: "running" };

test("a session still running shows its slot as running, not missed", () => {
  const s = buildState({
    liveRuns: [TSLA_ENTRY],
    qca: { connected: true, runs: [], sessions: [RUNNING_SESSION] },
    now: at("2026-11-20T17:58:00Z"),
  });
  const slot = s.timeline.find((t) => t.et.slice(11, 16) === "12:45");
  assert.equal(slot.state, "running");
  assert.match(slot.detail, /no message yet/);
  assert.equal(s.missed.some((m) => m.et.slice(11, 16) === "12:45"), false);
  assert.equal(s.running.length, 1);
  assert.equal(s.running[0].id, "sess_running");
  assert.equal(s.running[0].slot_et, "2026-11-20 12:45");
  // 132 minutes since the last published run, but the pipeline is working.
  assert.equal(s.stale, false);
});

test("without a running session the same slot is missed and the feed is stale", () => {
  const s = buildState({
    liveRuns: [TSLA_ENTRY],
    qca: { connected: true, runs: [], sessions: [{ ...RUNNING_SESSION, status: "idle" }] },
    now: at("2026-11-20T17:58:00Z"),
  });
  const slot = s.timeline.find((t) => t.et.slice(11, 16) === "12:45");
  assert.equal(slot.state, "missed");
  assert.equal(s.missed.some((m) => m.et.slice(11, 16) === "12:45"), true);
  assert.equal(s.running.length, 0);
  assert.equal(s.stale, true);
});

test("a session that started before the live window is ignored", () => {
  const s = buildState({
    liveRuns: [TSLA_ENTRY],
    qca: { connected: true, runs: [], sessions: [{ id: "sess_old", created_at: "2026-11-19T02:00:00Z", status: "running" }] },
    now: at("2026-11-20T17:58:00Z"),
  });
  assert.equal(s.running.length, 0);
  assert.equal(s.stale, true);
});
