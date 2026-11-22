// Turns raw runs into the panels the page renders.
import {
  etDateKey,
  fmtET,
  fmtSGT,
  inMarketHours,
  minutesBetween,
  parts,
  slotOf,
  TZ_ET,
  toDate,
} from "./clock.mjs";
import { expectedSlots, LIVE_SINCE_ISO, MISSED_GRACE_MINUTES } from "./schedules.mjs";
import { buildLedger } from "./ledger.mjs";

// A run fires on a 15-minute boundary. QCA gives the session start; Slack only
// gives the moment the message landed, so that one is rounded to the nearest
// boundary.
function assignSlot(run) {
  const at = toDate(run.at);
  if (run.source === "qca") return slotOf(at);
  return slotOf(new Date(at.getTime() + 7.5 * 60 * 1000));
}

function withNotify(raw, key) {
  const slot = assignSlot(raw);
  return {
    ...raw,
    dk: key,
    at: toDate(raw.at).toISOString(),
    slotDate: slot,
    slot: slot.toISOString(),
    sources: new Set([raw.source]),
    orders: (raw.parse?.notify || []).filter((n) => n.type === "ORDER"),
    fills: (raw.parse?.notify || []).filter((n) => n.type === "FILL"),
    exits: (raw.parse?.notify || []).filter((n) => n.type === "EXIT"),
    errors: (raw.parse?.notify || []).filter((n) => ["ERROR", "NO-STOP", "R9", "R10"].includes(n.type)),
    rejects: (raw.parse?.notify || []).filter((n) => n.type === "REJECT"),
  };
}

// One scheduled run per kind per slot, so the slot is the run's identity: the
// event stream reports it from the session start and Slack reports the same
// message a few seconds later, and their text is never byte-identical. Keying
// on the text counted every order, fill, rejection and error twice.
export function mergeRuns(runs) {
  const map = new Map();
  for (const raw of runs) {
    const slot = assignSlot(raw);
    const key = `${raw.kind}|${slot.toISOString()}`;
    const prev = map.get(key);
    if (!prev) {
      map.set(key, withNotify(raw, key));
      continue;
    }
    prev.sources.add(raw.source);
    if (raw.source === "qca") {
      // The event stream carries the Coordinator's own text and the session
      // start time, so it wins over the relayed Slack copy whichever arrived
      // first.
      const merged = withNotify(raw, key);
      merged.sources = prev.sources;
      merged.session_id = merged.session_id || prev.session_id || null;
      merged.run_id = merged.run_id || prev.run_id || null;
      map.set(key, merged);
    } else {
      prev.session_id = prev.session_id || raw.session_id || null;
      prev.run_id = prev.run_id || raw.run_id || null;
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

const inRegularSession = (iso) => {
  const d = toDate(iso);
  if (!d) return true;
  const p = parts(d, TZ_ET);
  const mins = +p.hour * 60 + +p.minute;
  return mins >= 570 && mins < (etDateKey(d) === "2026-11-27" ? 780 : 960);
};

function matchSlot(slots, at) {
  const t = at.getTime();
  return slots.find((s) => Math.abs(s.at.getTime() - t) < 7.5 * 60 * 1000) || null;
}

function plainEnglish(text) {
  return String(text || "")
    .replace(/\bORL\b/g, "opening-range low")
    .replace(/\bORH\b/g, "opening-range high")
    .replace(/\bQQQ\b/g, "QQQ (market filter)")
    .replace(/\bquote_ts\b/g, "quote timestamp")
    .replace(/\bquote_last\b/g, "latest stock price")
    .replace(/\b15m\b/g, "15-minute")
    .replace(/\s+Logged:[\s\S]*$/i, "")
    .trim();
}

function price(value) {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

// An entry order carries both a stop and a target. Side alone is ambiguous:
// a short entry can print as SHORT or SELL, and a buy can be an entry or a cover.
function isEntryOrder(o) {
  return o.target != null && o.stop != null;
}

function entrySide(orderSide) {
  if (orderSide === "BUY") return "LONG";
  if (orderSide === "SHORT" || orderSide === "SELL") return "SHORT";
  return null;
}

// A target line says what it closes: a buy covers a short, a sell closes a long.
function coveredSide(orderSide) {
  if (orderSide === "BUY") return "SHORT";
  if (orderSide === "SELL") return "LONG";
  return null;
}

function closingSide(heldSide) {
  if (heldSide === "SHORT") return "BUY";
  if (heldSide === "LONG") return "SELL";
  return null;
}

function summarizeProposal(proposal, run) {
  const p = proposal;
  const events = run.parse.notify.filter((n) => n.ticker === p.ticker);
  const rejected = events.find((n) => n.type === "REJECT");
  const approved = events.find((n) => n.type === "APPROVE");
  const order = events.find((n) => n.type === "ORDER" && (n.side === "BUY" || p.side === "SHORT"));
  const fill = events.find((n) => n.type === "FILL" && (order || ["BUY", "SHORT"].includes(p.side)));
  const escapedTicker = p.ticker.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const prose = run.text.split(/\r?\n/).filter((line) => !line.trim().startsWith("{")).join("\n");
  const statement = prose.match(new RegExp(`\\b${escapedTicker}\\s+(BUY|SHORT|CALL|PUT)(?: stock)? proposal:?\\s+([^\\n]+)`, "i"));
  const guardText = statement?.[2] || "";
  const explicitApproval = /^(?:ACCEPTED|APPROVED)\b/i.test(guardText);
  const explicitRejection = /^REJECTED\b/i.test(guardText);
  const side = p.side || statement?.[1]?.toUpperCase() || (order?.side === "BUY" ? "BUY" : null);
  const option = p.option;
  const prices = [];
  const addPrice = (label, value) => { if (price(value) != null) prices.push({ label, value }); };
  if (option) {
    addPrice("Option limit per share", option.limit);
    addPrice("Total premium", option.premium);
    addPrice("Option bid", option.bid);
    addPrice("Option ask", option.ask);
  } else {
    addPrice("Proposed stock limit", p.limit_price);
    addPrice("Initial stop", p.stop_price);
    addPrice("Profit target", p.target_price);
  }
  addPrice("Opening-range high", p.or_high);
  addPrice("Opening-range low", p.or_low);
  if (price(p.or_low) == null) {
    const low = guardText.match(/\bORL\s+\$?(\d[\d,]*(?:\.\d+)?)/i);
    if (low) addPrice("Opening-range low (reported by Guard)", Number(low[1].replace(/,/g, "")));
  }
  const scoutQuote = guardText.match(/Scout['’]s quote\s+\$?([\d,.]+)/i);
  if (scoutQuote) addPrice("Scout stock quote (reported by Guard)", Number(scoutQuote[1].replace(/,/g, "")));
  const liveQuote = guardText.match(new RegExp(`(?:live ${escapedTicker} last|my live snapshot)\\s+\\$?([\\d,.]+)`, "i"));
  if (liveQuote) addPrice("Guard live stock quote", Number(liveQuote[1].replace(/,/g, "")));
  if (order) addPrice("Submitted stock limit", order.limit);
  if (fill) addPrice("Stock fill price", fill.price);
  const outcome = rejected || explicitRejection ? "Rejected" : approved || explicitApproval || order || fill ? "Accepted" : p.side === "HOLD" ? "No entry proposed" : "Decision not reported";
  let reason = rejected ? `${rejected.rule}: ${rejected.reason}` : approved?.reason || ((explicitApproval || explicitRejection) ? guardText : "");
  if (!reason) reason = p.side === "HOLD"
    ? "Scout did not request a trade."
    : order || fill ? "Execution was reported, but Guard's acceptance reasoning was not included."
      : "The available message does not include Guard's decision; a proposal alone is not approval.";
  return {
    ticker: p.ticker,
    side,
    contract: option?.code || null,
    contracts: option?.contracts ?? null,
    prices,
    proposed_limit: price(option ? option.limit : p.limit_price),
    scout_reason: p.reason ? plainEnglish(p.reason) : "Scout's original reasoning was not included in the available message.",
    guard: { outcome, reason: plainEnglish(reason) },
    execution: fill ? `${fill.shares} shares filled.` : order ? "Order submitted; no fill confirmation in this message." : rejected || explicitRejection ? "Proposal rejected; this decision did not submit an entry order." : "No order or fill confirmation in this message.",
    at_sgt: fmtSGT(toDate(run.at)),
    at_et: fmtET(toDate(run.at)),
    source: sourceLabel(run.sources),
  };
}

function summarizeRun(run) {
  const p = run.parse;
  const proposals = new Map(p.proposals.map((proposal) => [proposal.ticker, proposal]));
  const prose = run.text.split(/\r?\n/).filter((line) => !line.trim().startsWith("{")).join("\n");
  for (const match of prose.matchAll(/\b([A-Z][A-Z.]{0,6})\s+(BUY|SHORT|CALL|PUT)(?: stock)? proposal:?\s+(?:REJECTED|ACCEPTED|APPROVED)\b/gi)) {
    const ticker = match[1].toUpperCase();
    if (!proposals.has(ticker)) proposals.set(ticker, { ticker, side: match[2].toUpperCase() });
  }
  for (const event of p.notify) {
    if ((["REJECT", "APPROVE"].includes(event.type) || (event.type === "ORDER" && event.side === "BUY")) && !proposals.has(event.ticker)) {
      proposals.set(event.ticker, { ticker: event.ticker });
    }
  }
  const cards = [...proposals.values()].map((proposal) => summarizeProposal(proposal, run));
  const entries = cards.filter((card) => card.side !== "HOLD");
  const holds = cards.filter((card) => card.side === "HOLD");
  const isQuiet = p.status?.type === "quiet" && p.status.buys === 0 && p.status.open_positions === 0 && p.status.guard === "not_called" && entries.length === 0;
  let overview;
  if (isQuiet) overview = "The Coordinator reported a quiet cycle: no entries, no open positions, and Guard was not called. HOLD can mean a failed rule, a closed entry window, or missing data — it does not necessarily mean a calm market. The reported status is not independent verification of all seven proposals.";
  else if (run.kind === "report") overview = "End-of-day account report. Proposal decisions below are collected from the available messages for this ET trading day, not from the report's temporary log files.";
  else if (run.kind === "flatten") overview = /already flat|nothing to (sell|flatten)/i.test(run.text)
    ? "The account was already flat. There were no positions to close."
    : "Guard ran the end-of-day close-out check. See the reported results below; a run alone does not confirm positions were closed.";
  else overview = `${p.status?.buys ?? entries.length} entry proposal(s) reported. ${p.status?.guard === "error" ? "Guard encountered an error." : p.status?.guard === "called" ? "Guard was called to check proposals or manage positions." : "Guard's participation was not reported."} Proposals are not orders or fills.`;
  const notes = [];
  if (p.equity != null) notes.push(`Reported account equity: $${p.equity.toLocaleString("en-US")}.`);
  if (p.dayPnl != null) notes.push(`Reported day profit/loss: $${p.dayPnl.toLocaleString("en-US")}.`);
  if (p.ordersPlaced != null) notes.push(`Orders placed in this run: ${p.ordersPlaced}.`);
  const ordersToday = run.text.match(/(?:Orders used(?: today)?|Orders today(?: \(R11\))?):\s*(\d+)\s*(?:of|\/)\s*20/i);
  if (ordersToday) notes.push(`Broker order count reported for the day: ${ordersToday[1]}.`);
  if (run.kind === "report" || run.kind === "flatten") {
    const positions = run.text.match(/\bOpen positions\s*:?\s*(\d+)/i);
    const openOrders = run.text.match(/\bOpen orders\s*:?\s*(\d+)/i);
    if (positions) notes.push(`Open positions reported: ${positions[1]}.`);
    if (openOrders) notes.push(`Open orders reported: ${openOrders[1]}.`);
  }
  if (p.status?.buys > entries.length) notes.push(`${p.status.buys - entries.length} proposal(s) have no stock-level details in this message.`);
  for (const event of p.notify) {
    if (["ERROR", "R9", "R10", "NO-STOP"].includes(event.type)) notes.push(plainEnglish(`${event.type}: ${event.what || ""} ${event.detail || ""}`));
    if (event.type === "EXIT") notes.push(`${event.ticker}: ${event.shares} shares exited at $${event.price}; ${plainEnglish(event.reason)}. Reported profit/loss: $${event.pnl}.`);
  }
  return { overview, proposals: entries, holds, notes };
}

export function buildState({ liveRuns = [], testRuns = [], qca = {}, slack = {}, now = new Date() }) {
  const liveSince = toDate(LIVE_SINCE_ISO);
  // A run cannot have finished in the future; if a timestamp claims it did, the
  // reporter's clock disagrees with ours by more than the 2-minute tolerance.
  const notFuture = (r) => toDate(r.at).getTime() <= now.getTime() + 120000;
  const live = liveRuns.filter(notFuture);
  const runs = mergeRuns(live);
  const ledger = buildLedger(runs);
  const expected = expectedSlots();

  // A session that has started but not yet published has no run to parse, so a
  // long cycle would otherwise show up as MISSED while it is still working.
  const runningSlots = new Map();
  for (const s of qca.sessions || []) {
    if (String(s.status || "").toLowerCase() !== "running") continue;
    const started = toDate(s.created_at);
    if (Number.isNaN(started.getTime())) continue;
    if (started.getTime() < liveSince.getTime() || started.getTime() > now.getTime() + 120000) continue;
    runningSlots.set(slotOf(started).toISOString(), { id: s.id, started });
  }

  // --- pre-flight -------------------------------------------------------
  const preRun = [...runs].reverse().find((r) => r.kind === "preflight");
  const preSlot = expected.find((s) => s.kind === "preflight");
  let preflight;
  if (preRun) {
    preflight = {
      state: preRun.parse.preflight ? (preRun.parse.preflight.ok ? "ok" : "failed") : "unknown",
      at: preRun.at,
      at_sgt: fmtSGT(toDate(preRun.at)),
      reason: preRun.parse.preflight ? preRun.parse.preflight.reason : "Pre-flight result not reported.",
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
  const exits = [];
  const rejects = [];
  const errors = [];
  // The last position list Guard rebuilt from the broker. It is the truth for the
  // panel; the event book above is only a fallback and can never remove a position
  // by itself (no cancel or ERROR line touches shares).
  let brokerList = null;

  for (const r of runs) {
    for (const o of r.orders) {
      const held = book.get(o.ticker);
      if (!held) {
        const entry = isEntryOrder(o);
        book.set(o.ticker, {
          ticker: o.ticker,
          shares: 0,
          entry: null,
          side: entry ? entrySide(o.side) : coveredSide(o.side),
          stop: o.stop,
          target: entry ? o.target : o.limit,
          ticket_id: o.ticket_id,
          order_id: o.order_id,
          target_order_id: o.order_id ?? null,
          opened_at: r.at,
        });
        continue;
      }
      // A later order with a limit and no target is the resting target at the
      // broker (buy-to-cover for a short, sell limit for a long), so its limit
      // is the live target, not the entry order's original number.
      if (o.limit != null && !isEntryOrder(o) && closingSide(held.side) === o.side) {
        held.target = o.limit;
        held.target_order_id = o.order_id ?? null;
        if (o.stop != null) held.stop = o.stop;
      }
    }
    for (const f of r.fills) {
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
      if (n.type === "TRAIL") {
        const p = book.get(n.ticker);
        if (p) p.stop = n.to;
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
    const bp = r.parse?.broker_positions;
    if (bp?.present) brokerList = { at: r.at, positions: bp.positions, sources: sourceLabel(r.sources) };
  }

  const eventPositions = [...book.values()]
    .filter((p) => (p.shares || 0) > 0)
    .map((p) => ({
      ...p,
      entry: p.entry == null ? null : Number(p.entry.toFixed(4)),
      pnl_open: null,
    }));

  let positions;
  let positions_source;
  if (brokerList) {
    positions = brokerList.positions.map((bp) => {
      const ev = book.get(bp.ticker) || {};
      const led = ledger.open.find((l) => l.ticker === bp.ticker);
      return {
        ticker: bp.ticker,
        side: bp.side || ev.side || null,
        shares: bp.shares,
        entry: bp.entry,
        stop: ev.stop ?? null,
        target: ev.target ?? null,
        target_order_id: ev.target_order_id ?? null,
        ticket_id: led?.ticket_id ?? ev.ticket_id ?? null,
        order_id: led?.entry_order_id ?? ev.order_id ?? null,
        opened_at: ev.opened_at ?? null,
        pnl_open: null,
        basis: "guard-broker-list",
      };
    });
    positions_source = {
      kind: "guard_broker_list",
      at: brokerList.at,
      at_sgt: fmtSGT(toDate(brokerList.at)),
      at_et: fmtET(toDate(brokerList.at)),
      sources: brokerList.sources,
      count: positions.length,
    };
  } else {
    positions = eventPositions.map((p) => ({ ...p, basis: "event-log" }));
    positions_source = { kind: "event_log", at: null, at_sgt: null, at_et: null, sources: "none", count: positions.length };
  }

  // A position still open at the end of the window, with the stop and target
  // held at the broker beside the round-trip it belongs to.
  const reference = positions_source.at || runs[runs.length - 1]?.at || null;
  const referenceDay = reference ? etDateKey(toDate(reference)) : null;
  const openNow = positions.map((p) => {
    const led = ledger.open.find((l) => l.ticker === p.ticker);
    const openedDay = p.opened_at ? etDateKey(toDate(p.opened_at)) : null;
    return {
      ticker: p.ticker,
      side: p.side,
      shares: p.shares,
      entry: p.entry,
      stop: p.stop,
      target: p.target,
      ticket_id: led?.ticket_id ?? p.ticket_id ?? null,
      entry_order_id: led?.entry_order_id ?? p.order_id ?? null,
      opened_at: p.opened_at ?? null,
      overnight: Boolean(openedDay && referenceDay && openedDay < referenceDay),
    };
  });
  const roundTrips = ledger.round_trips.map((t) => ({
    ...t,
    extended: Boolean(t.exit_at && !inRegularSession(t.exit_at)),
  }));

  // --- pnl ---------------------------------------------------------------
  const realised = exits.reduce((s, e) => s + (e.pnl || 0), 0);
  const dayPnlLine = [...runs].reverse().find((r) => r.parse?.dayPnl != null)?.parse.dayPnl ?? null;
  const r9 = [...runs].reverse().flatMap((r) => r.parse?.notify || []).find((n) => n.type === "R9");
  const equityRun = [...runs].reverse().find((r) => r.parse?.equity != null);
  const pnl = {
    // The round trips are the ledger's own arithmetic; the raw EXIT lines can
    // be missing a P&L field (or repeat one) and are only a fallback.
    realised: ledger.round_trips.length ? ledger.day_total : Number(realised.toFixed(2)),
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
  const timeline = cycleSlots.map((s) => {
    const run = runs.find((r) => r.kind === "cycle" && Math.abs(toDate(r.slot).getTime() - s.at.getTime()) < 60000);
    const late = now.getTime() > s.at.getTime() + MISSED_GRACE_MINUTES * 60000;
    let state;
    let detail = "";
    if (run) {
      const p = run.parse;
      if (run.errors.length) {
        state = "error";
        detail = run.errors.map((e) => e.what || e.type).join("; ");
      } else if ((p.status?.buys || 0) > 0 || run.orders.length) {
        state = "proposal";
        detail = `entry proposals=${p.status?.buys ?? "?"}; submitted orders=${run.orders.length}`;
      } else if (p.status?.type === "quiet" && p.status.buys === 0 && p.status.open_positions === 0 && p.status.guard === "not_called") {
        state = "quiet";
        detail = "All HOLD, no open positions reported; Guard not called";
      } else {
        state = "review";
        detail = `entry proposals=${p.status?.buys ?? "?"}; open positions=${p.status?.open_positions ?? "?"}; Guard=${p.status?.guard ?? "unknown"}`;
      }
    } else if (runningSlots.has(s.at.toISOString())) {
      const startedAt = runningSlots.get(s.at.toISOString()).started;
      state = "running";
      detail = `session started ${fmtSGT(startedAt)}; no message yet (${minutesBetween(now, startedAt)} min)`;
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

  const summaries = new Map(runs.map((r) => [r.dk, summarizeRun(r)]));
  const extraRuns = runs.filter((r) => r.kind !== "preflight");
  for (const report of extraRuns.filter((r) => r.kind === "report")) {
    const dayRuns = runs.filter((r) => r.kind === "cycle" && etDateKey(toDate(r.at)) === etDateKey(toDate(report.at)) && toDate(r.at) <= toDate(report.at));
    const summary = summaries.get(report.dk);
    if (dayRuns.length) {
      summary.proposals = dayRuns.flatMap((r) => summaries.get(r.dk).proposals);
      summary.holds = dayRuns.flatMap((r) => summaries.get(r.dk).holds);
      const reported = dayRuns.reduce((n, r) => n + Math.max(r.parse.status?.buys ?? 0, summaries.get(r.dk).proposals.length), 0);
      summary.notes.unshift(`${reported} entry proposal(s) reported across ${dayRuns.length} available cycle message(s); ${summary.proposals.filter((p) => p.guard.outcome === "Rejected").length} rejection(s) identified.`);
      if (reported > summary.proposals.length) summary.notes.push("Some proposal details are missing from the available cycle messages.");
    } else summary.notes.unshift("No cycle messages are available for this day; the proposal history is unknown, not zero.");
    summary.notes.push("This is a summary of received messages, not a live broker position query or a guarantee of complete daily history.");
  }

  // --- missed slots (any kind) -------------------------------------------
  const missed = expected
    .filter((s) => s.at.getTime() >= liveSince.getTime())
    .filter((s) => etDateKey(s.at) === today)
    .filter((s) => now.getTime() > s.at.getTime() + MISSED_GRACE_MINUTES * 60000)
    .filter((s) => !runs.some((r) => Math.abs(toDate(r.slot).getTime() - s.at.getTime()) < 60000))
    .filter((s) => !runningSlots.has(s.at.toISOString()))
    .map((s) => ({ slot: s.at.toISOString(), kind: s.kind, et: fmtET(s.at).slice(0, 16), sgt: fmtSGT(s.at).slice(0, 16) }));

  // --- freshness ----------------------------------------------------------
  const lastRun = runs.length ? toDate(runs[runs.length - 1].at) : null;
  const marketHours = inMarketHours(now);
  const sinceLast = lastRun ? minutesBetween(now, lastRun) : null;
  const running = [...runningSlots.entries()]
    .map(([slot, r]) => ({ slot, id: r.id, started: r.started, minutes: minutesBetween(now, r.started) }))
    .sort((a, b) => a.started - b.started)
    .map((r) => ({
      id: r.id,
      slot_et: fmtET(toDate(r.slot)).slice(0, 16),
      slot_sgt: fmtSGT(toDate(r.slot)).slice(0, 16),
      started_sgt: fmtSGT(r.started),
      minutes: r.minutes,
    }));
  // A live session is the pipeline working, not a stale feed.
  const stale = marketHours && (sinceLast == null || sinceLast > 20) && running.length === 0;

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
    running,
    preflight,
    timeline,
    extra_runs: extraRuns.map((r) => ({
      at: r.at,
      kind: r.kind,
      slot_sgt: fmtSGT(toDate(r.slot)),
      at_et: fmtET(toDate(r.at)),
      at_sgt: fmtSGT(toDate(r.at)),
      summary: summaries.get(r.dk),
      source: sourceLabel(r.sources),
      text: r.text,
    })),
    positions,
    positions_source,
    open_now: openNow,
    round_trips: roundTrips,
    round_trip_total: ledger.day_total,
    orders: ledger.orders,
    fills: ledger.fills,
    exits,
    pnl,
    rejections: { total: rejects.length, byRule, lines: rejects },
    errors,
    missed,
    counts: {
      runs: runs.length,
      quiet: runs.filter((r) => r.parse?.status?.type === "quiet" && r.parse.status.buys === 0 && r.parse.status.open_positions === 0 && r.parse.status.guard === "not_called").length,
      buys: runs.reduce((n, r) => n + (r.parse?.status?.buys || 0), 0),
      orders: ledger.orders.length,
      fills: ledger.fills.length,
      // A closing fill is an exit whether it arrived as an EXIT line or as a
      // restatement ("was covered … @353.137"), so count the ledger's.
      exits: ledger.round_trips.length,
    },
    test: {
      count: testRuns.length,
      runs: testRuns.map((r) => ({ at: r.at, kind: r.kind, source: r.source, text: r.text })),
    },
  };
}
