// Order and fill ledger built from the merged run text.
//
// One order row per order_id. One fill row per (order_id, qty, price), so the
// same fill reported by QCA and by Slack is one row, and a daily report that
// repeats an earlier FILL confirms it instead of creating a second one.
// Summary messages (the daily report) never create a fill or an order.
import { toDate } from "./clock.mjs";

const TICKER = "[A-Z][A-Z.]{0,6}";
const NOT_TICKERS = new Set([
  "POSITIONS", "POSITION", "OPEN", "STATE", "TRADES", "ORDERS", "ORDER", "FILL", "FILLED",
  "STOP", "TARGET", "EQUITY", "CASH", "SHARES", "STOCK", "STOCKS", "OPTION", "OPTIONS",
]);

const isNum = (v) => typeof v === "number" && Number.isFinite(v);
const num = (raw) => {
  const n = Number(String(raw).replace(/[,$%\s]/g, ""));
  return Number.isFinite(n) ? n : null;
};
const round = (v, d) => (isNum(v) ? Number(v.toFixed(d)) : null);

function sourceLabel(sources) {
  const arr = [...(sources || [])];
  if (!arr.length) return "none";
  return arr.length > 1 ? "qca+slack" : arr[0];
}

function heldFromRaw(side) {
  if (side === "BUY") return "LONG";
  if (side === "SHORT" || side === "SELL") return "SHORT";
  return null;
}

function closeAction(held) {
  if (held === "SHORT") return "COVER";
  if (held === "LONG") return "SELL";
  return null;
}

function isEntryOrder(o) {
  return o.stop != null && o.target != null;
}

function instrumentOf(order, entry) {
  if (!order) return entry?.held === "SHORT" ? "COVER" : entry?.held === "LONG" ? "SELL" : null;
  if (order.is_entry) return heldFromRaw(order.raw_side) === "SHORT" ? "SHORT" : "BUY";
  if (entry?.held === "SHORT") return "COVER";
  if (entry?.held === "LONG") return "SELL";
  return order.raw_side === "BUY" ? "COVER" : "SELL";
}

// "flatten, short covered at market" -> close-out; "resting target filled" ->
// take-profit. The order of the tests matters: a flatten can mention a target.
function reasonLabel(reason) {
  const text = String(reason || "");
  if (/flatten|time stop|close[- ]?out/i.test(text)) return "close-out";
  if (/target|take[- ]?profit/i.test(text)) return "take-profit";
  if (/scalp|timeout/i.test(text)) return "scalp timeout";
  if (/\bstop\b|trail|breach/i.test(text)) return "stop";
  return text || "close";
}

export function buildLedger(runs) {
  const orders = new Map();
  const entries = new Map();
  const fills = new Map();

  // The most recent closing order is the one still working: a cancelled target
  // that was re-placed later in the same cycle must not attract the fill.
  const closingOrder = (ticker, qty = null) =>
    [...orders.values()].reverse().find(
      (o) => o.ticker === ticker && !o.is_entry && (qty == null || o.qty === qty),
    ) || null;

  const addFill = ({ order_id = null, ticker, qty, price, at, sources, reason = null, pnl = null }) => {
    if (!ticker || !isNum(qty) || !isNum(price)) return null;
    const key = `${order_id ?? ticker}|${qty}|${price}`;
    const prev = fills.get(key);
    if (prev) {
      prev.reports += 1;
      if (prev.pnl == null && isNum(pnl)) prev.pnl = round(pnl, 2);
      if (!prev.reason && reason) prev.reason = reason;
      return prev;
    }
    const f = {
      key,
      order_id,
      ticker,
      qty,
      price,
      at,
      sources: new Set(sources || []),
      reason,
      pnl: isNum(pnl) ? round(pnl, 2) : null,
      reports: 1,
    };
    fills.set(key, f);
    const order = order_id ? orders.get(order_id) : null;
    if (order) order.fills.push(key);
    return f;
  };

  // A summary may only confirm a fill that an operational message already
  // reported. If no such fill exists, the summary is ignored.
  const confirmFill = ({ ticker, qty, price }) => {
    for (const f of fills.values()) {
      if (f.ticker === ticker && f.qty === qty && f.price === price) {
        f.reports += 1;
        return f;
      }
    }
    return null;
  };

  // Pass 1 - every ORDER line, so a fill can always be attributed to an order.
  for (const r of runs) {
    if (r.kind === "report") continue;
    for (const n of r.parse?.notify || []) {
      if (n.type !== "ORDER" || !n.order_id) continue;
      if (orders.has(n.order_id)) continue;
      const o = {
        order_id: String(n.order_id),
        ticket_id: n.ticket_id,
        ticker: n.ticker,
        raw_side: n.side,
        qty: n.shares,
        limit: n.limit,
        stop: n.stop,
        target: n.target,
        is_entry: isEntryOrder(n),
        at: r.at,
        sources: new Set(r.sources),
        notes: [],
        cancelled: false,
        fills: [],
        synthetic: false,
      };
      orders.set(o.order_id, o);
      if (o.is_entry && !entries.has(o.ticker)) {
        entries.set(o.ticker, { order_id: o.order_id, ticket_id: o.ticket_id, held: heldFromRaw(o.raw_side) });
      }
    }
  }

  // Pass 2 - fills and exits. Exits with an order id that has no ORDER line
  // become a close-out order row so the fill still has an order.
  for (const r of runs) {
    const summary = r.kind === "report";
    for (const n of r.parse?.notify || []) {
      if (n.type === "FILL") {
        if (summary) {
          confirmFill({ ticker: n.ticker, qty: n.shares, price: n.price });
          continue;
        }
        let o = n.order_id ? orders.get(String(n.order_id)) : null;
        if (!o && n.ticket_id) {
          o = [...orders.values()].find((x) => x.is_entry && x.ticket_id === n.ticket_id) || null;
        }
        addFill({
          order_id: o?.order_id ?? null,
          ticker: n.ticker,
          qty: n.shares,
          price: n.price,
          at: r.at,
          sources: r.sources,
        });
        continue;
      }
      if (n.type !== "EXIT") continue;
      if (summary) {
        confirmFill({ ticker: n.ticker, qty: n.shares, price: n.price });
        continue;
      }
      // An EXIT that names an order id is authoritative even when no ORDER
      // line for that id exists: the market close-out order is created here so
      // the fill belongs to it and not to an older, cancelled target.
      let o = n.order_id ? orders.get(String(n.order_id)) : null;
      if (!o && n.order_id) {
        const entry = entries.get(n.ticker);
        o = {
          order_id: String(n.order_id),
          ticket_id: entry?.ticket_id ?? null,
          ticker: n.ticker,
          raw_side: entry?.held === "SHORT" ? "BUY" : "SELL",
          qty: n.shares,
          limit: null,
          stop: null,
          target: null,
          is_entry: false,
          at: r.at,
          sources: new Set(r.sources),
          notes: ["market close-out"],
          cancelled: false,
          fills: [],
          synthetic: true,
        };
        orders.set(o.order_id, o);
      }
      if (!o) o = closingOrder(n.ticker, n.shares);
      if (!o) {
        const entry = entries.get(n.ticker);
        o = {
          order_id: null,
          ticket_id: entry?.ticket_id ?? null,
          ticker: n.ticker,
          raw_side: entry?.held === "SHORT" ? "BUY" : "SELL",
          qty: n.shares,
          limit: null,
          stop: null,
          target: null,
          is_entry: false,
          at: r.at,
          sources: new Set(r.sources),
          notes: ["market close-out"],
          cancelled: false,
          fills: [],
          synthetic: true,
        };
        orders.set(`exit:${r.at}:${n.ticker}`, o);
      }
      addFill({
        order_id: o.order_id,
        ticker: n.ticker,
        qty: n.shares,
        price: n.price,
        at: r.at,
        sources: r.sources,
        reason: n.reason,
        pnl: n.pnl,
      });
    }
  }

  // Pass 3 - fills and covers that Guard restates from the broker. These are
  // operational messages, not the report, and they are the only place the TSLA
  // entry fill and its take-profit cover appear before the daily report.
  for (const r of runs) {
    if (r.kind === "report") continue;
    const text = String(r.text || "");
    for (const m of text.matchAll(
      new RegExp(`\\b(${TICKER})\\s+(?:long|short)\\s+(\\d[\\d,]*)\\s*@\\s*\\$?([\\d.,]+)[^.\\n]{0,80}?\\bfill\\s+(\\d{6,})`, "gi"),
    )) {
      if (NOT_TICKERS.has(m[1].toUpperCase())) continue;
      const o = orders.get(m[4]);
      if (!o) continue;
      addFill({
        order_id: o.order_id,
        ticker: m[1].toUpperCase(),
        qty: num(m[2]),
        price: num(m[3]),
        at: r.at,
        sources: r.sources,
      });
    }
    const covered = [
      new RegExp(`\\b(${TICKER})\\s+(?:long|short)\\s+was\\s+covered\\b[^.\\n]{0,50}?@\\s*\\$?([\\d.,]+)`, "gi"),
      new RegExp(`\\b(${TICKER})\\b[^.\\n]{0,80}?\\b(?:long|short)\\s+([\\d.,]+)\\s+covered\\s+at\\s+\\$?([\\d.,]+)`, "gi"),
    ];
    for (const re of covered) {
      for (const m of text.matchAll(re)) {
        const ticker = m[1].toUpperCase();
        if (NOT_TICKERS.has(ticker)) continue;
        const price = num(m[m.length - 1]);
        const o = closingOrder(ticker, null);
        if (!o || !isNum(price)) continue;
        const tail = text.slice(m.index + m[0].length, m.index + m[0].length + 90);
        const pnl = tail.match(/([+-])\s*\$?([\d,]+(?:\.\d+)?)/);
        addFill({
          order_id: o.order_id,
          ticker,
          qty: o.qty,
          price,
          at: r.at,
          sources: r.sources,
          reason: "resting target filled",
          pnl: pnl ? Number(pnl[2].replace(/,/g, "")) * (pnl[1] === "-" ? -1 : 1) : null,
        });
      }
    }
  }

  // Pass 4 - cancellations. Only an id on a line that actually reports a
  // cancellation counts, so "cancel any unfilled order" and a plan for the
  // next run ("flatten will cancel 3412527") cannot mark anything by itself.
  for (const r of runs) {
    if (r.kind === "report") continue;
    for (const rawLine of String(r.text || "").split(/\r?\n/)) {
      const line = rawLine.trim();
      // A plan for the next run is not a cancellation that has happened.
      if (/\bNEXT:|\bwill\s+(?:cancel|close|be)\b/i.test(line)) continue;
      const ids = new Set();
      for (const re of [
        /\bcancell?ed\b[^.;]{0,60}?\border\s+(\d{6,})\b/gi,
        /\border\s+(\d{6,})\b[^.;]{0,40}?\bcancell?ed\b/gi,
        /\b(\d{6,})\s+[A-Z][A-Z.]{0,6}\s+cancelled\b/gi,
        /\bcancel(?:led)?(?:\s*\+\s*confirm)?\s+(?:target\s+|order\s+)?(\d{6,})\b/gi,
        /\bcancelled\s+(\d{6,})\b/gi,
      ]) {
        for (const m of line.matchAll(re)) ids.add(m[1]);
      }
      if (!ids.size) continue;
      const replacement = line.match(/(?:re-?placed?|replacement)[^;\n]{0,80}?\b(\d{6,})\b/i);
      for (const id of ids) {
        const o = orders.get(id);
        if (!o) continue;
        o.cancelled = true;
        if (replacement && replacement[1] !== id) o.notes.push(`replaced by ${replacement[1]}`);
        else if (/re-?placed?|replacement/i.test(line)) o.notes.push("replaced");
        if (/flatten|time stop|close[- ]?out/i.test(line)) o.notes.push("cancelled by close-out");
      }
    }
  }

  for (const o of orders.values()) {
    o.status = o.fills.length ? "FILLED" : o.cancelled ? "CANCELLED" : "WORKING";
  }

  const orderRows = [...orders.values()]
    .map((o) => {
      const entry = entries.get(o.ticker);
      return {
        at: o.at,
        ticket_id: entry?.ticket_id ?? o.ticket_id ?? null,
        ticker: o.ticker,
        side: instrumentOf(o, entry),
        shares: o.qty,
        limit: o.limit,
        stop: o.stop,
        target: o.target,
        order_id: o.order_id,
        status: o.status,
        note: [...new Set(o.notes)]
          .filter((n) => !(n === "replaced" && o.notes.some((x) => x.startsWith("replaced by"))))
          .join("; "),
        sources: sourceLabel(o.sources),
      };
    })
    .sort((a, b) => toDate(a.at) - toDate(b.at) || String(a.order_id).localeCompare(String(b.order_id)));

  const fillRows = [...fills.values()]
    .map((f) => {
      const o = f.order_id ? orders.get(f.order_id) : null;
      const entry = entries.get(f.ticker);
      return {
        at: f.at,
        order_id: f.order_id,
        ticket_id: entry?.ticket_id ?? o?.ticket_id ?? null,
        ticker: f.ticker,
        side: instrumentOf(o, entry),
        shares: f.qty,
        price: f.price,
        reason: f.reason || null,
        pnl: f.pnl,
        sources: sourceLabel(f.sources),
        confirmed: f.reports > 1,
      };
    })
    .sort((a, b) => toDate(a.at) - toDate(b.at) || String(a.order_id).localeCompare(String(b.order_id)));

  const roundTrips = [];
  const open = [];
  for (const [ticker, entry] of entries) {
    const entryFill = [...fills.values()].find((f) => f.order_id === entry.order_id);
    if (!entryFill) continue;
    const closes = [...fills.values()].filter(
      (f) => f.ticker === ticker && f.order_id !== entry.order_id && f.price != null,
    );
    const closedQty = closes.reduce((n, f) => n + f.qty, 0);
    const openQty = Math.max(0, entryFill.qty - closedQty);
    if (openQty > 0) {
      open.push({
        ticker,
        side: entry.held,
        shares: openQty,
        entry: round(entryFill.price, 2),
        entry_order_id: entry.order_id,
        ticket_id: entry.ticket_id,
      });
    }
    if (!closedQty) continue;
    const exitPrice =
      closes.reduce((s, f) => s + f.price * f.qty, 0) / closedQty;
    // The entry is a price level, so it is quoted in cents; the exit is the
    // print the broker reported and keeps its precision. Realised P&L is the
    // price difference, not the P&L restated in the exit line: 347.935 is an
    // averaged entry, and the round trip is 347.94 -> 344.09.
    const entryPrice = round(entryFill.price, 2);
    const pnl = (entry.held === "SHORT" ? entryPrice - exitPrice : exitPrice - entryPrice) * closedQty;
    const last = closes[closes.length - 1];
    roundTrips.push({
      ticker,
      side: entry.held.toLowerCase(),
      qty: closedQty,
      entry_price: entryPrice,
      entry_order_id: entry.order_id,
      entry_ticket: entry.ticket_id,
      entry_at: entryFill.at,
      exit_price: round(exitPrice, 4),
      exit_order_id: last.order_id,
      exit_reason: reasonLabel(last.reason),
      exit_at: last.at,
      pnl: round(pnl, 2),
    });
  }
  roundTrips.sort((a, b) => toDate(a.exit_at) - toDate(b.exit_at));

  return {
    orders: orderRows,
    fills: fillRows,
    round_trips: roundTrips,
    open,
    day_total: round(roundTrips.reduce((s, t) => s + (t.pnl || 0), 0), 2),
  };
}
