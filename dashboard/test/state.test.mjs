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
  assert.equal(byTime["11:00"], "buy");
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
