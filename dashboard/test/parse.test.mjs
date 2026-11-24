import test from "node:test";
import assert from "node:assert/strict";

import { isRunPayload, normalizeText, parseBrokerPositions, parseRun, runKind } from "../lib/parse.mjs";

const QUIET = "QUIET CYCLE | cycle_id=2026-11-19T15:00:12Z | buys=0 | open_positions=0 | guard=not_called";
const STATUS_CYCLE = "STATUS | cycle_id=2026-11-19T15:15:04Z | buys=1 | open_positions=0 | guard=called";
const STATUS_RUN = "STATUS | run=daily_report | guard=called";
const PREFLIGHT_OK = "PRE-FLIGHT OK";
const PREFLIGHT_FAIL = "PRE-FLIGHT FAILED: acc name mismatch (5829927)";

const BUY_BLOCK = [
  "ORDER T-20261119-AAPL-01 AAPL BUY 40 @ 231.12 | stop 228.20 | target 236.96 | order_id SO-9911",
  "FILL T-20261119-AAPL-01 AAPL 40 @ 231.08",
  "STOP AAPL 40 @ 228.20 | order_id SO-9912",
].join("\n");

const EXIT_LINE = "EXIT AAPL 40 @ 236.90 | target reached | P&L 232.80";

test("quiet cycle line", () => {
  const p = parseRun(QUIET);
  assert.equal(isRunPayload(p), true);
  assert.deepEqual(p.status, {
    type: "quiet",
    cycle_id: "2026-11-19T15:00:12Z",
    buys: 0,
    open_positions: 0,
    guard: "not_called",
  });
  assert.equal(runKind(p), "cycle");
});

test("status cycle line", () => {
  const p = parseRun(STATUS_CYCLE);
  assert.equal(p.status.type, "cycle");
  assert.equal(p.status.buys, 1);
  assert.equal(p.status.guard, "called");
});

test("entries= label from Coordinator v9", () => {
  const quiet = parseRun("QUIET CYCLE | cycle_id=2026-11-20T15:00:12Z | entries=0 | open_positions=0 | guard=not_called");
  assert.equal(quiet.status.type, "quiet");
  assert.equal(quiet.status.buys, 0);
  const called = parseRun("STATUS | cycle_id=2026-11-20T15:15:04Z | entries=1 | open_positions=0 | guard=called");
  assert.equal(called.status.type, "cycle");
  assert.equal(called.status.buys, 1);
  assert.equal(called.status.open_positions, 0);
});

test("status run lines", () => {
  const report = parseRun(STATUS_RUN);
  assert.equal(report.status.type, "run");
  assert.equal(report.status.run, "daily_report");
  assert.equal(runKind(report), "report");

  const flatten = parseRun("STATUS | run=flatten | guard=called");
  assert.equal(runKind(flatten), "flatten");

  const pre = parseRun("STATUS | run=pre-flight | guard=called");
  assert.equal(pre.status.run, "preflight");
  assert.equal(runKind(pre), "preflight");
});

test("pre-flight one-liners", () => {
  const ok = parseRun(PREFLIGHT_OK);
  assert.deepEqual(ok.preflight, { ok: true, reason: null });
  assert.equal(runKind(ok), "preflight");

  const bad = parseRun(PREFLIGHT_FAIL);
  assert.equal(bad.preflight.ok, false);
  assert.match(bad.preflight.reason, /acc name mismatch/);
});

test("embedded explicit pre-flight result from the live Slack relay", () => {
  const p = parseRun("Pre-flight complete (read-only, no orders). Result: PRE-FLIGHT OK.\nSTATUS | run=preflight | guard=called");
  assert.deepEqual(p.preflight, { ok: true, reason: null });
  assert.equal(runKind(p), "preflight");
});

test("embedded failed pre-flight preserves the reason", () => {
  const p = parseRun("Pre-flight complete. Result: **PRE-FLIGHT FAILED**: account name mismatch\nSTATUS | run=preflight | guard=called");
  assert.deepEqual(p.preflight, { ok: false, reason: "account name mismatch" });
});

test("pre-flight mentions and status-only messages do not invent an outcome", () => {
  for (const text of [
    "We expect PRE-FLIGHT OK when all checks pass.",
    "The previous message contained PRE-FLIGHT FAILED: account unavailable.",
    "STATUS | run=preflight | guard=called",
  ]) {
    assert.equal(parseRun(text).preflight, null);
  }
});

test("a pre-flight failure is not overwritten by success in the same message", () => {
  for (const text of [
    "PRE-FLIGHT FAILED: account unavailable\nResult: PRE-FLIGHT OK",
    "PRE-FLIGHT OK\nResult: PRE-FLIGHT FAILED: account unavailable",
    "Result: PRE-FLIGHT OK; Result: PRE-FLIGHT FAILED: account unavailable",
  ]) {
    assert.deepEqual(parseRun(text).preflight, { ok: false, reason: "account unavailable" });
  }
});

test("buy with fill and stop", () => {
  const p = parseRun(BUY_BLOCK);
  assert.equal(p.notify.length, 3);
  const [order, fill, stop] = p.notify;
  assert.deepEqual(order, {
    type: "ORDER",
    ticket_id: "T-20261119-AAPL-01",
    ticker: "AAPL",
    side: "BUY",
    shares: 40,
    limit: 231.12,
    stop: 228.2,
    target: 236.96,
    order_id: "SO-9911",
  });
  assert.deepEqual(fill, { type: "FILL", ticket_id: "T-20261119-AAPL-01", ticker: "AAPL", shares: 40, price: 231.08, order_id: null });
  assert.deepEqual(stop, { type: "STOP", ticker: "AAPL", shares: 40, price: 228.2, order_id: "SO-9912" });
});

test("exit with pnl", () => {
  const p = parseRun(EXIT_LINE);
  assert.deepEqual(p.notify[0], {
    type: "EXIT",
    ticker: "AAPL",
    shares: 40,
    price: 236.9,
    reason: "target reached",
    pnl: 232.8,
    order_id: null,
  });
});

test("rejections, errors, kill switches", () => {
  const text = [
    "REJECT T-20261119-NVDA-01 NVDA R3 outside the entry window",
    "REJECT cycle-abc TSLA R4 quote is stale",
    "ERROR sim_trade_input_order | broker returned 500",
    "NO-STOP META stop could not be placed, sold at market",
    "R9 TRIGGERED day_pnl -1520.40 | no new entries today",
    "R10 TRIGGERED drawdown -5.20% | flattened, human review required",
  ].join("\n");
  const p = parseRun(text);
  const rejectsSeen = p.notify.filter((n) => n.type === "REJECT");
  assert.deepEqual(rejectsSeen.map((n) => n.rule), ["R3", "R4"]);
  const byType = Object.fromEntries(p.notify.map((n) => [n.type, n]));
  assert.equal(byType.ERROR.what, "sim_trade_input_order");
  assert.equal(byType["NO-STOP"].ticker, "META");
  assert.equal(byType.R9.day_pnl, -1520.4);
  assert.equal(byType.R10.drawdown, "-5.20%");
});

// Each scheduled run is a fresh new_session, so Guard's own log files never exist
// at start and peak equity falls back to max(100000, live equity). That scaffolding
// is reported as INFO so the errors panel keeps only events that affect trading.
test("missing-log-file scaffolding is INFO, real failures stay ERROR", () => {
  const text = [
    "ERROR log files missing at run start | decisions.jsonl/equity.json/tickets.json absent; created this run; no trading impact",
    "ERROR local log files (decisions.jsonl, tickets.json, equity.json) missing at daily-report run | created this run",
    "ERROR peak-equity log source missing | used live equity and starting capital",
    "ERROR decisions.jsonl audit gap | no file-write tool bound this session",
    "ERROR option market data degraded | realtime option quote permission required",
    "ERROR Scout payload invalid | narrative not proposal JSON",
    "ERROR clock skew | cycle_id 18:00:18Z vs market clock 18:13:28Z, skew 13.2 min",
  ].join("\n");
  const p = parseRun(text);
  assert.equal(p.notify.filter((n) => n.type === "INFO").length, 4);
  assert.deepEqual(
    p.notify.filter((n) => n.type === "ERROR").map((n) => n.what),
    ["option market data degraded", "Scout payload invalid", "clock skew"],
  );
});

test("bullet and bold decoration from a relay is tolerated", () => {
  const p = parseRun("- **QUIET CYCLE** | cycle_id=2026-11-19T16:00:00Z | buys=0 | open_positions=1 | guard=not_called");
  assert.equal(p.status.type, "quiet");
  assert.equal(p.status.open_positions, 1);
});

test("chat text and listings are not run payloads", () => {
  for (const text of [
    "",
    "wassup",
    "hello",
    "Ok everything is setup well to trade today?",
    "Scout cycle complete for 2026-11-19; awaiting Guard.",
    "Guard 本轮评估结果如下（原文转发）",
    "Schedules: mag7-cycle-A-2026-11-19-to-25 at */15 10-14 * * 1-5",
    ".",
  ]) {
    const p = parseRun(text);
    assert.equal(isRunPayload(p), false, `should not parse: ${text}`);
  }
});

test("equity and day pnl are picked out of Guard prose", () => {
  const p = parseRun([
    "State rebuilt from broker: equity $100,000, 0 positions, 0 orders today, day P&L $0.",
    QUIET,
  ].join("\n"));
  assert.equal(p.equity, 100000);
  assert.equal(p.dayPnl, 0);
  assert.equal(parseRun("P&L: stock $0.00, option $0.00, day total $0.00.").dayPnl, 0);
  assert.equal(parseRun("P&L: day total $-150.25.").dayPnl, -150.25);
});

test("scout proposal json lines are kept but never make a run payload on their own", () => {
  const line = '{"cycle_id":"2026-11-19T15:00:00Z","agent":"Scout","ticker":"AAPL","side":"HOLD"}';
  const p = parseRun(line);
  assert.equal(p.proposals.length, 1);
  assert.equal(isRunPayload(p), false);
});

test("normalizeText collapses trailing whitespace noise", () => {
  assert.equal(normalizeText("  a  \r\n\n\n b  "), "a \n b");
});

test("repeated NOTIFY rejections and inline notifications are parsed once", () => {
  const aapl = "NOTIFY REJECT 2026-11-19T18:15:25Z AAPL R4 quote_ts 18:15:25Z is 5m34s old (>2min)";
  const p = parseRun(`${aapl}\n${aapl}\nGuard cycle complete. NOTIFY: REJECT 2026-11-19T19:00:43Z TSLA entry-checklist-4 price below ORL, past the chase limit`);
  assert.equal(p.notify.length, 2);
  assert.equal(p.notify[0].ticker, "AAPL");
  assert.equal(p.notify[1].ticker, "TSLA");
  assert.equal(p.notify[1].rule, "ENTRY-CHECKLIST-4");
});

test("approval is distinct from an order or fill", () => {
  const p = parseRun("NOTIFY APPROVE T-20261119-AAPL-01 AAPL R1-R13 passed; current quote and breakout verified");
  assert.equal(p.notify.length, 1);
  assert.equal(p.notify[0].type, "APPROVE");
  assert.equal(p.notify[0].reason, "R1-R13 passed; current quote and breakout verified");
});

test("a SHORT entry order is parsed, with its software stop and target (live 2026-11-20 15:45Z)", () => {
  const p = parseRun("ORDER T-20261120-TSLA-01 TSLA SHORT 68 @ 364.02 | stop 369.48 (software) | target 353.10 | order_id 3412158");
  assert.equal(p.notify.length, 1);
  assert.deepEqual(p.notify[0], {
    type: "ORDER",
    ticket_id: "T-20261120-TSLA-01",
    ticker: "TSLA",
    side: "SHORT",
    shares: 68,
    limit: 364.02,
    stop: 369.48,
    target: 353.1,
    order_id: "3412158",
  });
});

test("order fields survive Guard's annotations in any order", () => {
  const cover = parseRun("ORDER T-20261120-TSLA-03 TSLA BUY 68 @ 353.14 | resting target re-placed | software stop 369.52 | order_id 3412522");
  assert.deepEqual(cover.notify[0], {
    type: "ORDER",
    ticket_id: "T-20261120-TSLA-03",
    ticker: "TSLA",
    side: "BUY",
    shares: 68,
    limit: 353.14,
    stop: 369.52,
    target: null,
    order_id: "3412522",
  });
  const shortEntry = parseRun("ORDER T-20261120-AAPL-01 AAPL SELL 72 @ 347.84 | software stop 353.15 | target 337.50 | order_id 3412521");
  assert.equal(shortEntry.notify[0].side, "SELL");
  assert.equal(shortEntry.notify[0].stop, 353.15);
  assert.equal(shortEntry.notify[0].target, 337.5);
});

test("a trailing stop is read as a stop move, not as an exit", () => {
  const p = parseRun("TRAIL TSLA stop 369.52 -> 361.65");
  assert.deepEqual(p.notify[0], { type: "TRAIL", ticker: "TSLA", from: 369.52, to: 361.65 });
});

test("broker-rebuilt position lists parse in each format Guard writes", () => {
  const labelled = parseBrokerPositions("- Positions: AAPL short 72 @347.935 (+64.08), TSLA short 68 @364.06 (+533.19).");
  assert.equal(labelled.present, true);
  assert.deepEqual(labelled.positions.map((p) => [p.ticker, p.side, p.shares, p.entry]), [
    ["AAPL", "SHORT", 72, 347.935],
    ["TSLA", "SHORT", 68, 364.06],
  ]);

  const parenthesised = parseBrokerPositions("Positions: 1 stock (TSLA short 68 @ 364.06, fill 3412158 rebuilt from broker), 0 options.");
  assert.deepEqual(parenthesised.positions.map((p) => [p.ticker, p.shares, p.entry]), [["TSLA", 68, 364.06]]);

  const sideFromHeader = parseBrokerPositions("State rebuilt: ..., 2 open stock shorts (AAPL 72 @347.935, TSLA 68 @364.06), 0 options");
  assert.deepEqual(sideFromHeader.positions.map((p) => [p.ticker, p.side, p.shares]), [
    ["AAPL", "SHORT", 72],
    ["TSLA", "SHORT", 68],
  ]);

  assert.equal(parseBrokerPositions("Open positions 0; open orders 0.").at_zero, true);
});

test("a trailing option count never turns a named position line into a flat", () => {
  // Verbatim 17:00Z line: one named short plus a trailing "(option positions 0, …)".
  const named = parseBrokerPositions("open positions: AAPL short \u221272 only (option positions 0, exposure 24.8%)");
  assert.equal(named.present, false, "an unparsed named line must not read as flat");
  assert.deepEqual(named.positions, []);

  const flat = parseBrokerPositions("Open positions: 0 stocks, 0 options.");
  assert.equal(flat.at_zero, true);
});

test("a position count without names never becomes an authoritative list", () => {
  for (const text of [
    "State rebuilt: equity $100,257.40, orders today 6/20, positions 2/3 stocks + 0 options.",
    "Open positions 2; open orders 2.",
    "equity $100,000, 0 positions, 0 open orders, 0 orders today",
  ]) {
    assert.equal(parseBrokerPositions(text).present, false, `should not be authoritative: ${text}`);
  }
});

test("Scout JSON is preserved without stripping arithmetic or markup from reasons", () => {
  const proposal = { agent: "Scout", ticker: "TSLA", side: "SHORT", reason: "quote_last >= ORL * 0.99 is FALSE" };
  const p = parseRun(JSON.stringify(proposal));
  assert.deepEqual(p.proposals, [proposal]);
  for (const ticker of [123, {}, null, "<script>"]) {
    assert.equal(parseRun(JSON.stringify({ ...proposal, ticker })).proposals.length, 0);
  }
  assert.equal(parseRun(JSON.stringify({ ...proposal, agent: "Guard" })).proposals.length, 0);
  assert.equal(parseRun("null").proposals.length, 0);
});
