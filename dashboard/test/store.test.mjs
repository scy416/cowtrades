import test from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, readFile, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { parseRun, runKind } from "../lib/parse.mjs";
import { appendRuns, decisionKeys } from "../lib/store.mjs";

function run({ at, source = "qca", text }) {
  const parse = parseRun(text);
  return { source, id: `${source}:${at}`, at, text, parse, kind: runKind(parse) };
}

const QUIET_TEXT = "QUIET CYCLE | cycle_id=2026-11-19T15:00:10Z | buys=0 | open_positions=0 | guard=not_called";

test("appendRuns writes one line per run and never duplicates", async () => {
  const dir = await mkdtemp(join(tmpdir(), "dash-store-"));
  const path = join(dir, "decisions.jsonl");

  const first = appendRuns(path, [run({ at: "2026-11-19T15:00:11Z", text: QUIET_TEXT })]);
  assert.equal(first, 1);

  const again = appendRuns(path, [
    run({ at: "2026-11-19T15:00:11Z", text: QUIET_TEXT }),
    run({ at: "2026-11-19T15:00:19Z", source: "slack", text: QUIET_TEXT }),
  ]);
  assert.equal(again, 0, "the same cycle seen through both sources must not append twice");

  const lines = (await readFile(path, "utf8")).trim().split("\n");
  assert.equal(lines.length, 1);
  const rec = JSON.parse(lines[0]);
  assert.equal(rec.cycle_id, "2026-11-19T15:00:10Z");
  assert.equal(rec.kind, "cycle");
});

test("a later cycle is a different record", async () => {
  const dir = await mkdtemp(join(tmpdir(), "dash-store-"));
  const path = join(dir, "decisions.jsonl");

  appendRuns(path, [run({ at: "2026-11-19T16:00:08Z", text: QUIET_TEXT.replace("15:00:10Z", "16:00:02Z") })]);
  appendRuns(path, [
    run({
      at: "2026-11-19T16:15:09Z",
      text: [
        "STATUS | cycle_id=2026-11-19T16:15:02Z | buys=1 | open_positions=0 | guard=called",
        "ORDER T-20261119-AAPL-01 AAPL BUY 40 @ 231.12 | stop 228.20 | target 236.96 | order_id SO-9911",
      ].join("\n"),
    }),
  ]);

  const lines = (await readFile(path, "utf8")).trim().split("\n");
  assert.equal(lines.length, 2);
  const second = JSON.parse(lines[1]);
  assert.equal(second.slot, "2026-11-19T16:15:00.000Z");
});

test("an unreadable log line does not stop the append", async () => {
  const dir = await mkdtemp(join(tmpdir(), "dash-store-"));
  const path = join(dir, "decisions.jsonl");
  await writeFile(path, "not json at all\n{}\n", "utf8");

  const n = appendRuns(path, [run({ at: "2026-11-19T15:00:11Z", text: QUIET_TEXT })]);
  assert.equal(n, 1);
  const lines = (await readFile(path, "utf8")).trim().split("\n");
  assert.equal(lines.length, 3);
});

test("two different cycle_id=unknown runs are both logged", async () => {
  const dir = await mkdtemp(join(tmpdir(), "dash-store-"));
  const path = join(dir, "decisions.jsonl");
  appendRuns(path, [
    run({ at: "2026-11-20T16:00:34Z", text: "ERROR invalid Scout output | no entries\nSTATUS | cycle_id=unknown | entries=unknown | open_positions=unknown | guard=called" }),
  ]);
  appendRuns(path, [
    run({ at: "2026-11-20T17:00:34Z", text: "ERROR guard exception | retry next cycle\nSTATUS | cycle_id=unknown | entries=unknown | open_positions=unknown | guard=called" }),
  ]);
  const lines = (await readFile(path, "utf8")).trim().split("\n");
  assert.equal(lines.length, 2, "a placeholder cycle_id must not collapse distinct runs");
  assert.equal([...decisionKeys({ cycle_id: "unknown" })].some((k) => k.startsWith("cycle:")), false);
});

test("decisionKeys de-duplicates on cycle id and ticket id", () => {
  const rec = {
    cycle_id: "2026-11-19T16:00:02Z",
    notify: [
      { type: "ORDER", ticket_id: "T-20261119-AAPL-01", order_id: "SO-9911" },
      { type: "FILL", ticket_id: "T-20261119-AAPL-01" },
    ],
  };
  const keys = [...decisionKeys(rec)];
  assert.ok(keys.includes("cycle:2026-11-19T16:00:02Z"));
  assert.ok(keys.includes("ticket:T-20261119-AAPL-01:ORDER"));
  assert.ok(keys.includes("ticket:T-20261119-AAPL-01:FILL"));
  assert.ok(keys.includes("order:SO-9911"));
});
