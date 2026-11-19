// Turns raw runs into the panels the page renders.
import {
  etDateKey,
  fmtET,
  fmtSGT,
  inMarketHours,
  minutesBetween,
  slotOf,
  toDate,
} from "./clock.mjs";
import { normalizeText } from "./parse.mjs";
import { expectedSlots, LIVE_SINCE_ISO, MISSED_GRACE_MINUTES } from "./schedules.mjs";

function hash(s) {
  let h = 2166136261;
  for (let i = 0; i < s.length; i += 1) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0).toString(16);
}

// A run fires on a 15-minute boundary. QCA gives the session start; Slack only
// gives the moment the message landed, so that one is rounded to the nearest
// boundary.
function assignSlot(run) {
  const at = toDate(run.at);
  if (run.source === "qca") return slotOf(at);
  return slotOf(new Date(at.getTime() + 7.5 * 60 * 1000));
}

export function mergeRuns(runs) {
  const map = new Map();
  for (const raw of runs) {
    const at = toDate(raw.at);
    const key = `${raw.kind}|${hash(normalizeText(raw.text || "") + "|" + (raw.parse?.status?.cycle_id || ""))}`;
    const prev = map.get(key);
    if (!prev) {
      map.set(key, {
        ...raw,
        dk: key,
        at: at.toISOString(),
        slotDate: assignSlot(raw),
        slot: assignSlot(raw).toISOString(),
        sources: new Set([raw.source]),
        orders: (raw.parse?.notify || []).filter((n) => n.type === "ORDER"),
        fills: (raw.parse?.notify || []).filter((n) => n.type === "FILL"),
        exits: (raw.parse?.notify || []).filter((n) => n.type === "EXIT"),
        errors: (raw.parse?.notify || []).filter((n) => ["ERROR", "NO-STOP", "R9", "R10"].includes(n.type)),
        rejects: (raw.parse?.notify || []).filter((n) => n.type === "REJECT"),
      });
    } else {
      prev.sources.add(raw.source);
      if (raw.source === "qca" && !prev.session_id) {
        prev.session_id = raw.session_id;
        prev.run_id = raw.run_id;
      }
    }
  }
  return [...map.values()].sort((a, b) => toDate(a.at) - toDate(b.at));
}

function sourceLabel(sources) {
  const arr = [...sources];
  if (arr.length === 0) return "none";
  if (arr.length > 1) return "qca+slack";
  return arr[0];
}

function matchSlot(slots, at) {
  const t = at.getTime();
  return slots.find((s) => Math.abs(s.at.getTime() - t) < 7.5 * 60 * 1000) || null;
}

export function buildState({ liveRuns = [], testRuns = [], qca = {}, slack = {}, now = new Date() }) {
  const liveSince = toDate(LIVE_SINCE_ISO);
  // A run cannot have finished in the future; if a timestamp claims it did, the
  // reporter's clock disagrees with ours by more than the 2-minute tolerance.
  const notFuture = (r) => toDate(r.at).getTime() <= now.getTime() + 120000;
  const live = liveRuns.filter(notFuture);
  const runs = mergeRuns(live);
  const expected = expectedSlots();

  // --- pre-flight -------------------------------------------------------
  const preRun = [...runs].reverse().find((r) => r.kind === "preflight");
  const preSlot = expected.find((s) => s.kind === "preflight");
  let preflight;
  if (preRun) {
    preflight = {
      state: preRun.parse.preflight?.ok ? "ok" : "failed",
      at: preRun.at,
      at_sgt: fmtSGT(toDate(preRun.at)),
      reason: preRun.parse.preflight?.reason || null,
      source: sourceLabel(preRun.sources),
    };
  } else if (etDateKey(now) > etDateKey(preSlot.at)) {
    preflight = { state: "n/a", at: null, reason: "one-off pre-flight, 2026-11-19 09:45 ET", source: "none" };
  } else if (now.getTime() > preSlot.at.getTime() + MISSED_GRACE_MINUTES * 60000) {
    preflight = { state: "missing", at: null, reason: "no pre-flight message received", source: "none" };
  } else {
    preflight = { state: "pending", at: null, reason: `due ${fmtSGT(preSlot.at)}`, source: "none" };
  }

  // --- positions, orders, fills, exits ----------------------------------
  const book = new Map();
  const orders = [];
  const fills = [];
  const exits = [];
  const rejects = [];
  const errors = [];

  for (const r of runs) {
    for (const o of r.orders) {
      orders.push({ ...o, at: r.at, sources: sourceLabel(r.sources) });
      if (!book.has(o.ticker)) {
        book.set(o.ticker, { ticker: o.ticker, shares: 0, entry: null, stop: o.stop, target: o.target, ticket_id: o.ticket_id, order_id: o.order_id, opened_at: r.at });
      }
    }
    for (const f of r.fills) {
      fills.push({ ...f, at: r.at, sources: sourceLabel(r.sources) });
      const p = book.get(f.ticker) || { ticker: f.ticker, shares: 0, entry: null, stop: null, target: null };
      const total = p.shares + (f.shares || 0);
      p.entry = total > 0 ? ((p.entry || 0) * p.shares + (f.price || 0) * (f.shares || 0)) / total : f.price;
      p.shares = total;
      if (p.ticket_id == null) p.ticket_id = f.ticket_id;
      book.set(f.ticker, p);
    }
    for (const n of r.parse?.notify || []) {
      if (n.type === "STOP") {
        const p = book.get(n.ticker);
        if (p) p.stop = n.price;
        else book.set(n.ticker, { ticker: n.ticker, shares: 0, entry: null, stop: n.price, target: null });
      }
      if (n.type === "EXIT") {
        exits.push({ ...n, at: r.at, sources: sourceLabel(r.sources) });
        const p = book.get(n.ticker);
        if (p) p.shares = Math.max(0, (p.shares || 0) - (n.shares || 0));
      }
    }
    for (const j of r.rejects) {
      rejects.push({ ...j, at: r.at, sources: sourceLabel(r.sources) });
    }
    for (const e of r.errors) {
      errors.push({ ...e, at: r.at, sources: sourceLabel(r.sources) });
    }
    if (r.parse?.status?.guard === "error") {
      errors.push({ type: "GUARD-ERROR", what: "guard returned an error", detail: r.parse.status.cycle_id || "", at: r.at, sources: sourceLabel(r.sources) });
    }
    if (r.parse?.preflight && !r.parse.preflight.ok) {
      errors.push({ type: "PRE-FLIGHT", what: "pre-flight failed", detail: r.parse.preflight.reason || "", at: r.at, sources: sourceLabel(r.sources) });
    }
  }

  const positions = [...book.values()]
    .filter((p) => (p.shares || 0) > 0)
    .map((p) => ({
      ...p,
      entry: p.entry == null ? null : Number(p.entry.toFixed(4)),
      pnl_open: null,
    }));

  // --- pnl ---------------------------------------------------------------
  const realised = exits.reduce((s, e) => s + (e.pnl || 0), 0);
  const dayPnlLine = [...runs].reverse().find((r) => r.parse?.dayPnl != null)?.parse.dayPnl ?? null;
  const r9 = [...runs].reverse().flatMap((r) => r.parse?.notify || []).find((n) => n.type === "R9");
  const equityRun = [...runs].reverse().find((r) => r.parse?.equity != null);
  const pnl = {
    realised: Number(realised.toFixed(2)),
    day_pnl: r9 ? r9.day_pnl : dayPnlLine,
    equity: equityRun ? equityRun.parse.equity : null,
    equity_at: equityRun ? equityRun.at : null,
    basis: r9 ? "R9 day_pnl line" : dayPnlLine != null ? "day_pnl in Guard text" : "no day P&L line yet",
  };

  // --- rejections by rule -------------------------------------------------
  const byRule = {};
  for (let i = 1; i <= 13; i += 1) byRule[`R${i}`] = 0;
  byRule.other = 0;
  for (const j of rejects) {
    const rule = String(j.rule || "").toUpperCase();
    if (Object.prototype.hasOwnProperty.call(byRule, rule)) byRule[rule] += 1;
    else byRule.other += 1;
  }

  // --- cycle timeline -----------------------------------------------------
  const today = etDateKey(now);
  const cycleSlots = expected.filter((s) => s.kind === "cycle" && etDateKey(s.at) === today);
  const usedRuns = new Set();
  const timeline = cycleSlots.map((s) => {
    const run = runs.find((r) => r.kind === "cycle" && Math.abs(toDate(r.slot).getTime() - s.at.getTime()) < 60000);
    if (run) usedRuns.add(run.dk);
    const late = now.getTime() > s.at.getTime() + MISSED_GRACE_MINUTES * 60000;
    let state;
    let detail = "";
    if (run) {
      const p = run.parse;
      if (run.errors.length) {
        state = "error";
        detail = run.errors.map((e) => e.what || e.type).join("; ");
      } else if ((p.status?.buys || 0) > 0 || run.orders.length) {
        state = "buy";
        detail = `buys=${p.status?.buys ?? "?"} orders=${run.orders.length}`;
      } else if (p.status?.type === "quiet") {
        state = "quiet";
        detail = "guard=not_called";
      } else {
        state = "quiet";
        detail = `buys=${p.status?.buys ?? "?"} open=${p.status?.open_positions ?? "?"}`;
      }
    } else if (late) {
      state = "missed";
      detail = "expected fire, no message";
    } else {
      state = "pending";
      detail = "not due yet";
    }
    return {
      slot: s.at.toISOString(),
      et: fmtET(s.at).slice(0, 16),
      sgt: fmtSGT(s.at).slice(0, 16),
      state,
      detail,
      source: run ? sourceLabel(run.sources) : "none",
      at: run ? run.at : null,
    };
  });

  // Runs from the live window that the timeline did not place (flatten/report,
  // or a cycle outside today's slots) still belong somewhere.
  const extraRuns = runs.filter((r) => !usedRuns.has(r.dk) && r.kind !== "preflight");

  // --- missed slots (any kind) -------------------------------------------
  const missed = expected
    .filter((s) => s.at.getTime() >= liveSince.getTime())
    .filter((s) => etDateKey(s.at) === today)
    .filter((s) => now.getTime() > s.at.getTime() + MISSED_GRACE_MINUTES * 60000)
    .filter((s) => !runs.some((r) => Math.abs(toDate(r.slot).getTime() - s.at.getTime()) < 60000))
    .map((s) => ({ slot: s.at.toISOString(), kind: s.kind, et: fmtET(s.at).slice(0, 16), sgt: fmtSGT(s.at).slice(0, 16) }));

  // --- freshness ----------------------------------------------------------
  const lastRun = runs.length ? toDate(runs[runs.length - 1].at) : null;
  const marketHours = inMarketHours(now);
  const sinceLast = lastRun ? minutesBetween(now, lastRun) : null;
  const stale = marketHours && (sinceLast == null || sinceLast > 20);

  const panelSource = sourceLabel(new Set(runs.flatMap((r) => [...r.sources])));

  return {
    generated_at: now.toISOString(),
    now_sgt: fmtSGT(now),
    now_et: fmtET(now),
    market_hours: marketHours,
    live_since: LIVE_SINCE_ISO,
    sources: {
      qca: { connected: Boolean(qca.connected), reason: qca.reason || null, runs: qca.runs?.length ?? 0 },
      slack: { connected: Boolean(slack.connected), reason: slack.reason || null, needed: slack.needed || null, runs: slack.runs?.length ?? 0 },
      live: panelSource,
    },
    last_run_at: lastRun ? lastRun.toISOString() : null,
    last_run_sgt: lastRun ? fmtSGT(lastRun) : null,
    last_run_et: lastRun ? fmtET(lastRun) : null,
    minutes_since_last_run: sinceLast,
    stale,
    preflight,
    timeline,
    extra_runs: extraRuns.map((r) => ({
      at: r.at,
      kind: r.kind,
      slot_sgt: fmtSGT(toDate(r.slot)),
      summary: r.parse?.status?.type === "run" ? `run=${r.parse.status.run}` : r.parse?.status?.cycle_id || "",
      source: sourceLabel(r.sources),
      text: r.text,
    })),
    positions,
    orders,
    fills,
    exits,
    pnl,
    rejections: { total: rejects.length, byRule, lines: rejects },
    errors,
    missed,
    counts: {
      runs: runs.length,
      quiet: runs.filter((r) => r.parse?.status?.type === "quiet").length,
      buys: runs.reduce((n, r) => n + (r.parse?.status?.buys || 0), 0),
      orders: orders.length,
      fills: fills.length,
      exits: exits.length,
    },
    test: {
      count: testRuns.length,
      runs: testRuns.map((r) => ({ at: r.at, kind: r.kind, source: r.source, text: r.text })),
    },
  };
}
