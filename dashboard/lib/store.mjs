// Appends every parsed run to logs/decisions.jsonl once, so the repo keeps the
// evidence. De-duplication is by content key plus ticket / order / cycle ids.
import { existsSync, readFileSync, appendFileSync } from "node:fs";
import { slotOf } from "./clock.mjs";

export function loadDecisions(path) {
  if (!existsSync(path)) return [];
  const out = [];
  let text = "";
  try {
    text = readFileSync(path, "utf8");
  } catch {
    return [];
  }
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    try {
      out.push(JSON.parse(line));
    } catch {
      // keep unparsed legacy lines out of the structured view
    }
  }
  return out;
}

// "unknown" is what Guard writes when its Scout payload was malformed. It is not
// unique, so it must never be a de-duplication key: two different error cycles
// both carry it and the second would be dropped from the log.
const PLACEHOLDER_ID = /^(unknown|null|n\/a|none|-+|—+)$/i;

export function decisionKeys(rec) {
  const keys = new Set();
  if (rec.dk) keys.add(rec.dk);
  if (rec.cycle_id && !PLACEHOLDER_ID.test(String(rec.cycle_id).trim())) keys.add(`cycle:${rec.cycle_id}`);
  for (const n of rec.notify || []) {
    if (n.ticket_id) keys.add(`ticket:${n.ticket_id}:${n.type}`);
    if (n.order_id) keys.add(`order:${n.order_id}`);
  }
  return keys;
}

function hash(s) {
  let h = 2166136261;
  for (let i = 0; i < s.length; i += 1) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0).toString(16);
}

function slotFor(run) {
  if (run.slot) return run.slot;
  const at = new Date(run.at);
  // Slack gives the moment the message landed, QCA the session start; either
  // way the run belongs to the 15-minute boundary it is closest to.
  return slotOf(new Date(at.getTime() + (run.source === "slack" ? 7.5 * 60 * 1000 : 0))).toISOString();
}

function recordFor(run) {
  const p = run.parse || {};
  const dk = run.dk || `${run.kind}|${hash(`${run.text || ""}|${p.status?.cycle_id || ""}`)}`;
  return {
    logged_at: new Date().toISOString(),
    dk,
    source: run.source,
    slot: slotFor(run),
    at: run.at,
    kind: run.kind,
    session_id: run.session_id || null,
    run_id: run.run_id || null,
    schedule_id: run.schedule_id || null,
    cycle_id: p.status?.cycle_id ?? null,
    status: p.status ?? null,
    preflight: p.preflight ?? null,
    equity: p.equity ?? null,
    day_pnl: p.dayPnl ?? null,
    orders_placed: p.ordersPlaced ?? null,
    notify: p.notify ?? [],
  };
}

export function appendRuns(path, runs) {
  const existing = loadDecisions(path);
  const seen = new Set();
  for (const rec of existing) {
    for (const k of decisionKeys(rec)) seen.add(k);
  }
  const lines = [];
  for (const run of runs) {
    const rec = recordFor(run);
    const keys = [...decisionKeys(rec)];
    if (keys.some((k) => seen.has(k))) continue;
    for (const k of keys) seen.add(k);
    lines.push(JSON.stringify(rec));
  }
  if (lines.length) appendFileSync(path, lines.join("\n") + "\n", "utf8");
  return lines.length;
}
