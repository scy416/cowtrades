// Regression tests from the real Friday 2026-11-20 messages captured in
// fixtures/friday-20261120.json. No network: every run is parsed from the file.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { parseRun, runKind } from "../lib/parse.mjs";
import { buildState } from "../lib/state.mjs";

const FIX = JSON.parse(
  readFileSync(new URL("./fixtures/friday-20261120.json", import.meta.url), "utf8"),
);

const runs = [
  ...FIX.sessions.map((s) => {
    const parse = parseRun(s.text);
    return { source: "qca", at: s.created_at, kind: runKind(parse), parse, text: s.text };
  }),
  ...FIX.slack_copies.map((c) => {
    const parse = parseRun(c.text);
    return { source: "slack", at: c.at, kind: runKind(parse), parse, text: c.text };
  }),
];

const state = buildState({ liveRuns: runs, now: new Date("2026-11-20T22:00:00Z") });

test("one order row per order id, with the lifecycle status", () => {
  const byId = new Map(state.orders.map((o) => [o.order_id, o]));
  assert.equal(state.orders.length, 6);
  assert.deepEqual([...byId.keys()].sort(), [
    "3412158", "3412292", "3412521", "3412522", "3412527", "3413288",
  ]);
  assert.equal(byId.get("3412158").status, "FILLED");
  assert.equal(byId.get("3412292").status, "CANCELLED");
  assert.equal(byId.get("3412292").note, "replaced by 3412522");
  assert.equal(byId.get("3412521").status, "FILLED");
  assert.equal(byId.get("3412522").status, "FILLED");
  assert.equal(byId.get("3412527").status, "CANCELLED");
  assert.match(byId.get("3412527").note, /close-out/);
  assert.equal(byId.get("3413288").status, "FILLED");
  assert.match(byId.get("3413288").note, /close-out/);
});

test("every filled order appears once, with no duplicate from Slack or the report", () => {
  assert.equal(state.fills.length, 4);
  const keys = state.fills.map((f) => `${f.order_id}|${f.shares}|${f.price}`);
  assert.equal(new Set(keys).size, 4);
  assert.deepEqual(keys.sort(), [
    "3412158|68|364.06",
    "3412521|72|347.935",
    "3412522|68|353.137",
    "3413288|72|344.09",
  ]);
  // The daily report repeats both entry fills and both exits; it adds nothing.
  const reportOnly = buildState({
    liveRuns: runs.filter((r) => r.kind === "report"),
    now: new Date("2026-11-20T22:00:00Z"),
  });
  assert.equal(reportOnly.fills.length, 0);
  assert.equal(reportOnly.orders.length, 0);
});

test("each fill carries the time of the message that first reported it", () => {
  const at = (id) => state.fills.find((f) => f.order_id === id).at;
  assert.equal(at("3412158"), "2026-11-20T16:00:00.000Z");
  assert.equal(at("3412521"), "2026-11-20T16:15:00.000Z");
  assert.equal(at("3412522"), "2026-11-20T17:00:00.000Z");
  assert.equal(at("3413288"), "2026-11-20T20:45:00.000Z");
});

test("labels are BUY, SHORT, COVER and SELL", () => {
  const side = (id) => state.fills.find((f) => f.order_id === id).side;
  assert.equal(side("3412158"), "SHORT");
  assert.equal(side("3412521"), "SHORT");
  assert.equal(side("3412522"), "COVER");
  assert.equal(side("3413288"), "COVER");
});

test("one ticket per position, shared by its entry and its exit orders", () => {
  const byId = new Map(state.orders.map((o) => [o.order_id, o]));
  assert.equal(byId.get("3412158").ticket_id, "T-20261120-TSLA-01");
  assert.equal(byId.get("3412522").ticket_id, "T-20261120-TSLA-01");
  assert.equal(byId.get("3412292").ticket_id, "T-20261120-TSLA-01");
  assert.equal(byId.get("3412521").ticket_id, "T-20261120-AAPL-01");
  assert.equal(byId.get("3412527").ticket_id, "T-20261120-AAPL-01");
  assert.equal(byId.get("3413288").ticket_id, "T-20261120-AAPL-01");
});

test("round trips are the two short covers, in exit order, with the day total", () => {
  assert.equal(state.round_trips.length, 2);
  const [tsla, aapl] = state.round_trips;
  assert.deepEqual(
    {
      ticker: tsla.ticker, side: tsla.side, qty: tsla.qty,
      entry: tsla.entry_price, entry_order: tsla.entry_order_id,
      exit: tsla.exit_price, reason: tsla.exit_reason, exit_order: tsla.exit_order_id,
      pnl: tsla.pnl,
    },
    {
      ticker: "TSLA", side: "short", qty: 68,
      entry: 364.06, entry_order: "3412158",
      exit: 353.137, reason: "take-profit", exit_order: "3412522",
      pnl: 742.76,
    },
  );
  assert.deepEqual(
    {
      ticker: aapl.ticker, side: aapl.side, qty: aapl.qty,
      entry: aapl.entry_price, entry_order: aapl.entry_order_id,
      exit: aapl.exit_price, reason: aapl.exit_reason, exit_order: aapl.exit_order_id,
      pnl: aapl.pnl,
    },
    {
      ticker: "AAPL", side: "short", qty: 72,
      entry: 347.94, entry_order: "3412521",
      exit: 344.09, reason: "close-out", exit_order: "3413288",
      pnl: 277.2,
    },
  );
  assert.equal(state.round_trip_total, 1019.96);
  assert.deepEqual(state.open_now, []);
});

test("the report's own count does not decide the ledger", () => {
  assert.equal(state.counts.orders, 6);
  assert.equal(state.counts.fills, 4);
  assert.equal(state.counts.exits, 2);
});

test("round trips and open positions carry the session and overnight tags", () => {
  assert.deepEqual(state.round_trips.map((t) => t.extended), [false, false]);
  const qca = runs
    .filter((r) => r.source === "qca")
    .sort((a, b) => a.at.localeCompare(b.at));
  const retime = (at, to) => ({ ...qca.find((r) => r.at === at), at: to });

  const early = qca.filter((r) => r.at <= "2026-11-20T16:15:00Z");
  const late = buildState({
    liveRuns: [
      ...early,
      retime("2026-11-20T17:00:00Z", "2026-11-20T21:30:00Z"),
      retime("2026-11-20T20:45:00Z", "2026-11-20T21:35:00Z"),
      retime("2026-11-20T21:10:00Z", "2026-11-20T21:40:00Z"),
    ],
    now: new Date("2026-11-20T22:00:00Z"),
  });
  assert.equal(late.round_trips.length, 2);
  assert.equal(late.round_trips.every((t) => t.extended), true);

  const held = buildState({
    liveRuns: [
      qca.find((r) => r.at === "2026-11-20T16:15:00Z"),
      qca.find((r) => r.at === "2026-11-20T17:00:00Z"),
      retime("2026-11-20T18:30:00Z", "2026-11-24T14:45:00Z"),
    ],
    now: new Date("2026-11-24T15:00:00Z"),
  });
  assert.equal(held.open_now.length, 1);
  assert.equal(held.open_now[0].overnight, true);

  const sameDay = buildState({
    liveRuns: [
      qca.find((r) => r.at === "2026-11-20T16:15:00Z"),
      qca.find((r) => r.at === "2026-11-20T18:30:00Z"),
    ],
    now: new Date("2026-11-20T19:00:00Z"),
  });
  assert.equal(sameDay.open_now.length, 1);
  assert.equal(sameDay.open_now[0].overnight, false);
});
