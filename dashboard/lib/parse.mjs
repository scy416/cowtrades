// Parses the text a run posts to Slack / returns from the Coordinator.
//
// The grammar is the one the Coordinator and Guard prompts define:
//   QUIET CYCLE | cycle_id=<id> | entries=<n> | open_positions=<n> | guard=<...>
//   STATUS | cycle_id=<id> | entries=<n> | open_positions=<n> | guard=<...>
//   STATUS | run=flatten|daily_report|preflight | guard=<...>
//   ORDER|FILL|STOP|TRAIL|EXIT|REJECT|ERROR|R9 TRIGGERED|R10 TRIGGERED|NO-STOP ...
//   PRE-FLIGHT OK | PRE-FLIGHT FAILED: <reason>
// Guard also restates the position list it rebuilt from the broker, in prose.
// That list is the panel's truth; ORDER/FILL events are only a fallback.
// Coordinator v9 counts every non-HOLD proposal and writes entries=; messages before
// it wrote buys= for the same slot, so both labels parse into the same field.
// Anything else in the message is ignored.

const TICKER = "[A-Z][A-Z.]{0,6}";

function num(raw) {
  if (raw == null) return null;
  const cleaned = String(raw).replace(/[,$%\s]/g, "");
  if (!/^-?\d+(\.\d+)?$/.test(cleaned)) return null;
  return Number(cleaned);
}

// Guard writes plain text, but relaying can pick up list markers or bold.
// Asterisks and backticks are decoration only: no field in the grammar uses them
// (underscores do, in daily_report / not_called, so those stay).
function cleanLine(line) {
  return line
    .replace(/[*`]/g, "")
    .replace(/^[\s>•-]+/, "")
    .replace(/\s+$/, "")
    .trim();
}

const RE = {
  quiet: /^QUIET CYCLE\s*\|\s*cycle_id=(\S+)\s*\|\s*(?:buys|entries)=(\S+)\s*\|\s*open_positions=(\S+)\s*\|\s*guard=(\S+)/i,
  statusCycle: /^STATUS\s*\|\s*cycle_id=(\S+)\s*\|\s*(?:buys|entries)=(\S+)\s*\|\s*open_positions=(\S+)\s*\|\s*guard=(\S+)/i,
  statusRun: /^STATUS\s*\|\s*run=([a-z_ -]+)\s*\|\s*guard=(\S+)/i,
  preflightOk: /(?:^|\bResult:\s*)PRE-FLIGHT OK\b/i,
  preflightFail: /(?:^|\bResult:\s*)PRE-FLIGHT FAILED\b\s*:?\s*(.*)$/i,
  // Guard writes the instrument as the side: SHORT/COVER join BUY/SELL. The stop
  // and target fields are read separately because Guard annotates them freely
  // ("stop 369.48 (software)", "software stop 353.15", "resting profit target").
  order: new RegExp(`^ORDER\\s+(\\S+)\\s+(${TICKER})\\s+(BUY|SELL|SHORT|COVER)\\s+(\\d+)\\s*@\\s*([\\d.,]+)`, "i"),
  orderStop: /(?:\bsoftware\s+)?\bstop\s+\$?([\d.,]+)/i,
  orderTarget: /\btarget\s+\$?([\d.,]+)/i,
  orderId: /\border_id\s*[:=]?\s*(\S+)/i,
  trail: new RegExp(`^TRAIL\\s+(${TICKER})\\s+(?:stop\\s+)?([\\d.,]+)\\s*(?:->|=>|→)\\s*([\\d.,]+)`, "i"),
  fill: new RegExp(`^FILL\\s+(\\S+)\\s+(${TICKER})\\s+(\\d+)\\s*@\\s*([\\d.,]+)`, "i"),
  stop: new RegExp(`^STOP\\s+(${TICKER})\\s+(\\d+)\\s*@\\s*([\\d.,]+)\\s*\\|\\s*order_id\\s*(\\S+)`, "i"),
  exit: new RegExp(`^EXIT\\s+(${TICKER})\\s+(\\d+)\\s*@\\s*([\\d.,]+)\\s*\\|\\s*(.+?)\\s*\\|\\s*P&L\\s*(-?[\\d.,]+)`, "i"),
  approve: new RegExp(`^(?:APPROVE|ACCEPT)\\s+(\\S+)\\s+(${TICKER})\\s+(.+)$`, "i"),
  reject: new RegExp(`^REJECT\\s+(\\S+)\\s+(${TICKER})\\s+(\\S+)\\s*(.*)$`, "i"),
  error: /^ERROR\s+(.+?)\s*\|\s*(.*)$/i,
  r9: /^R9 TRIGGERED\s+day_pnl\s+(-?[\d.,]+)\s*\|\s*(.*)$/i,
  r10: /^R10 TRIGGERED\s+drawdown\s+(-?[\d.,]+%?)\s*\|\s*(.*)$/i,
  nostop: new RegExp(`^NO-STOP\\s+(${TICKER})\\s*(.*)$`, "i"),
  ordersPlaced: /ORDERS PLACED:\s*(\d+)/i,
  equity: /equity[^0-9$]{0,16}\$?([\d,]+(?:\.\d+)?)/i,
  dayPnl: /(?:day[\s_]*(?:p\s*&\s*l|pnl)[^0-9-]{0,16}|day total\s*[:=]?\s*\$)(-?[\d,]+(?:\.\d+)?)/i,
};

export function parseRun(text) {
  const out = {
    status: null,
    preflight: null,
    notify: [],
    proposals: [],
    equity: null,
    dayPnl: null,
    ordersPlaced: null,
  };
  const body = String(text || "");
  for (const raw of body.split(/\r?\n/)) {
    const json = raw.trim();
    if (json.startsWith("{") && json.endsWith("}")) {
      try {
        const obj = JSON.parse(json);
        if (obj?.agent === "Scout" && typeof obj.ticker === "string" && /^[A-Z][A-Z.]{0,6}$/.test(obj.ticker)) out.proposals.push(obj);
      } catch {}
      continue;
    }
    const line = cleanLine(raw).replace(/^.*?\bNOTIFY\s*:?\s+(?=(?:REJECT|APPROVE|ACCEPT|ORDER|FILL|EXIT|ERROR)\b)/i, "");
    if (!line) continue;

    let m;
    if ((m = line.match(RE.quiet))) {
      out.status = {
        type: "quiet",
        cycle_id: m[1],
        buys: num(m[2]),
        open_positions: num(m[3]),
        guard: m[4],
      };
      continue;
    }
    if ((m = line.match(RE.statusCycle))) {
      out.status = {
        type: "cycle",
        cycle_id: m[1],
        buys: num(m[2]),
        open_positions: num(m[3]),
        guard: m[4],
      };
      continue;
    }
    if ((m = line.match(RE.statusRun))) {
      const raw = m[1].trim().toLowerCase().replace(/[ -]+/g, "_").replace(/_+/g, "_");
      const run = raw === "dailyreport" || raw === "daily_report" ? "daily_report" : raw === "pre_flight" ? "preflight" : raw;
      out.status = {
        type: "run",
        run,
        guard: m[2],
      };
      continue;
    }
    if ((m = line.match(RE.preflightFail))) {
      out.preflight = { ok: false, reason: m[1].trim() || null };
      continue;
    }
    if (RE.preflightOk.test(line)) {
      if (out.preflight?.ok !== false) out.preflight = { ok: true, reason: null };
      continue;
    }
    if ((m = line.match(RE.order))) {
      const stop = line.match(RE.orderStop);
      const target = line.match(RE.orderTarget);
      const orderId = line.match(RE.orderId);
      out.notify.push({
        type: "ORDER",
        ticket_id: m[1],
        ticker: m[2].toUpperCase(),
        side: m[3].toUpperCase(),
        shares: num(m[4]),
        limit: num(m[5]),
        stop: stop ? num(stop[1]) : null,
        target: target ? num(target[1]) : null,
        order_id: orderId ? orderId[1] : null,
      });
      continue;
    }
    if ((m = line.match(RE.trail))) {
      out.notify.push({ type: "TRAIL", ticker: m[1].toUpperCase(), from: num(m[2]), to: num(m[3]) });
      continue;
    }
    if ((m = line.match(RE.fill))) {
      const fillId = line.match(RE.orderId);
      out.notify.push({
        type: "FILL",
        ticket_id: m[1],
        ticker: m[2].toUpperCase(),
        shares: num(m[3]),
        price: num(m[4]),
        order_id: fillId ? fillId[1] : null,
      });
      continue;
    }
    if ((m = line.match(RE.stop))) {
      out.notify.push({
        type: "STOP",
        ticker: m[1].toUpperCase(),
        shares: num(m[2]),
        price: num(m[3]),
        order_id: m[4],
      });
      continue;
    }
    if ((m = line.match(RE.exit))) {
      const exitId = line.match(RE.orderId);
      out.notify.push({
        type: "EXIT",
        ticker: m[1].toUpperCase(),
        shares: num(m[2]),
        price: num(m[3]),
        reason: m[4].trim(),
        pnl: num(m[5]),
        order_id: exitId ? exitId[1] : null,
      });
      continue;
    }
    if ((m = line.match(RE.approve))) {
      out.notify.push({ type: "APPROVE", ref: m[1], ticker: m[2].toUpperCase(), reason: m[3].trim() });
      continue;
    }
    if ((m = line.match(RE.reject))) {
      out.notify.push({
        type: "REJECT",
        ref: m[1],
        ticker: m[2].toUpperCase(),
        rule: m[3].toUpperCase(),
        reason: m[4].trim(),
      });
      continue;
    }
    if ((m = line.match(RE.r10))) {
      out.notify.push({ type: "R10", drawdown: m[1], detail: m[2].trim() });
      continue;
    }
    if ((m = line.match(RE.r9))) {
      out.notify.push({ type: "R9", day_pnl: num(m[1]), detail: m[2].trim() });
      continue;
    }
    if ((m = line.match(RE.error))) {
      const what = m[1].trim();
      const detail = m[2].trim();
      // Every scheduled run is a fresh sandbox (new_session), so Guard's own log
      // files never exist at start; that is expected scaffolding, not a failure.
      const scaffolding =
        /^(?:local )?log files?\b.*\bmissing\b/i.test(what) ||
        /^peak-equity log source missing\b/i.test(what) ||
        /^decisions\.jsonl audit gap\b/i.test(what);
      out.notify.push({ type: scaffolding ? "INFO" : "ERROR", what, detail });
      continue;
    }
    if ((m = line.match(RE.nostop))) {
      out.notify.push({ type: "NO-STOP", ticker: m[1].toUpperCase(), detail: m[2].trim() });
      continue;
    }
  }

  out.notify = [...new Map(out.notify.map((n) => [JSON.stringify(n), n])).values()];
  out.broker_positions = parseBrokerPositions(body);
  const eq = body.match(RE.equity);
  if (eq) out.equity = num(eq[1]);
  const dp = body.match(RE.dayPnl);
  if (dp) out.dayPnl = num(dp[1]);
  const op = body.match(RE.ordersPlaced);
  if (op) out.ordersPlaced = num(op[1]);

  return out;
}

// A message is a run payload only if it carries one of the documented signals.
// Chat replies ("wassup", "hello") and schedule listings are not.
export function isRunPayload(parsed) {
  return Boolean(parsed && (parsed.status || parsed.preflight || parsed.notify.length));
}

export function runKind(parsed) {
  if (!parsed) return "unknown";
  if (parsed.preflight) return "preflight";
  if (parsed.status && parsed.status.type === "run") {
    if (parsed.status.run === "preflight") return "preflight";
    if (parsed.status.run === "flatten") return "flatten";
    if (parsed.status.run === "daily_report") return "report";
  }
  if (parsed.status || parsed.proposals.length || parsed.notify.length) return "cycle";
  return "unknown";
}

// Guard rebuilds its state from the broker every cycle and restates it, e.g.
//   - Positions: AAPL short 72 @347.935 (+64.08), TSLA short 68 @364.06 (+533.19).
//   Positions: 1 stock (TSLA short 68 @ 364.06, fill 3412158 rebuilt from broker), 0 options.
//   2 open stock shorts (AAPL 72 @347.935, TSLA 68 @364.06), 0 options
//   Open positions 0; open orders 0.
// A count without names ("positions 2/3 stocks") is not an authoritative list and
// is ignored, so it can never wipe the tickers parsed from an earlier cycle.
const POS_ITEM = /\b([A-Z][A-Z.]{0,6})\s+(?:(long|short)\s+)?(\d[\d,]*)\s*@\s*\$?([\d,]+(?:\.\d+)?)/g;
const NOT_TICKERS = new Set([
  "FILL", "FILLED", "FILLS", "ORDER", "ORDERS", "STOP", "STOPS", "TARGET", "TARGETS",
  "TOTAL", "SHORT", "LONG", "POSITION", "POSITIONS", "OPTION", "OPTIONS", "SHARES",
  "ENTRY", "AVG", "COST", "VALUE", "PNL", "PL", "NOTE", "LEFT", "OF",
  "BUY", "SELL", "COVER", "LIMIT", "MARKET",
]);

function positionItems(segment, sideHint) {
  const out = [];
  for (const m of segment.matchAll(POS_ITEM)) {
    if (NOT_TICKERS.has(m[1].toUpperCase())) continue;
    const shares = num(m[3]);
    const entry = num(m[4]);
    if (shares == null || shares <= 0 || entry == null) continue;
    out.push({
      ticker: m[1].toUpperCase(),
      side: (m[2] || sideHint || "").toUpperCase() || null,
      shares,
      entry,
    });
  }
  return out;
}

export function parseBrokerPositions(text) {
  const body = String(text || "");
  const found = [];
  let authoritative = false;
  let zero = false;

  for (const raw of body.split(/\r?\n/)) {
    const line = cleanLine(raw);
    const labelled = line.match(/\bPositions\s*:\s*(.+)$/i);
    const opened = line.match(/\b(?:Open positions)\s*:?\s*(\d+)\b(.*)$/i);
    if (labelled) {
      authoritative = true;
      const items = positionItems(labelled[1], null);
      if (items.length) found.push(...items);
      // Only a segment that starts with the count is a flat statement. Guard also
      // writes "open positions: AAPL short −72 only (option positions 0, ...)",
      // where the trailing "0" must not be read as zero stock positions.
      else if (/^\s*(?:0|none|flat)\b/i.test(labelled[1])) zero = true;
    }
    if (opened) {
      authoritative = true;
      const items = positionItems(opened[2] || "", null);
      if (items.length) found.push(...items);
      else if (Number(opened[1]) === 0) zero = true;
    }
    const listed = line.match(/\b(\d+)\s+open\s+stock\s+(longs?|shorts?)\s*\(([^)]*)\)/i);
    if (listed) {
      authoritative = true;
      const hint = /short/i.test(listed[2]) ? "SHORT" : "LONG";
      const items = positionItems(listed[3], hint);
      if (items.length) found.push(...items);
      else if (Number(listed[1]) === 0) zero = true;
    }
  }

  if (!authoritative) return { present: false, positions: [], at_zero: false };
  const unique = new Map();
  for (const p of found) unique.set(`${p.ticker}:${p.side || ""}`, p);
  const positions = [...unique.values()];
  return { present: positions.length > 0 || zero, positions, at_zero: zero && positions.length === 0 };
}

export function normalizeText(text) {
  return String(text || "")
    .replace(/\r/g, "")
    .replace(/[ \t]+/g, " ")
    .replace(/\n{2,}/g, "\n")
    .trim();
}
