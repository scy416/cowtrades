import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import { isRunPayload, parseRun, runKind } from "../lib/parse.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const fixture = JSON.parse(await readFile(join(here, "fixtures", "slack-real.json"), "utf8"));

test("messages captured from the real Slack channel parse the way the panel expects", () => {
  for (const m of fixture.messages) {
    const p = parseRun(m.text);
    if (m.expect === "preflight") {
      assert.equal(isRunPayload(p), true, `should parse: ${m.ts}`);
      assert.equal(p.preflight.ok, true);
      assert.equal(p.status.run, "preflight");
      assert.equal(runKind(p), "preflight");
      assert.equal(p.ordersPlaced, null);
      assert.match(m.text, /acc_id 5829927/);
    } else {
      assert.equal(isRunPayload(p), false, `should not parse: ${m.text.slice(0, 60)}`);
    }
  }
});
