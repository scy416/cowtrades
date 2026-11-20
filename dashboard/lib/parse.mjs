// Parses the text a run posts to Slack / returns from the Coordinator.
//
// The grammar is the one the Coordinator and Guard prompts define:
//   QUIET CYCLE | cycle_id=<id> | entries=<n> | open_positions=<n> | guard=<...>
//   STATUS | cycle_id=<id> | entries=<n> | open_positions=<n> | guard=<...>
//   STATUS | run=flatten|daily_report|preflight | guard=<...>
//   ORDER|FILL|STOP|EXIT|REJECT|ERROR|R9 TRIGGERED|R10 TRIGGERED|NO-STOP ...
//   PRE-FLIGHT OK | PRE-FLIGHT FAILED: <reason>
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
  preflightOk: /^PRE-FLIGHT OK\b/i,
  preflightFail: /^PRE-FLIGHT FAILED\b\s*:?\s*(.*)$/i,
  order: new RegExp(`^ORDER\\s+(\\S+)\\s+(${TICKER})\\s+(BUY|SELL)\\s+(\\d+)\\s*@\\s*([\\d.,]+)\\s*\\|\\s*stop\\s*([\\d.,]+)\\s*\\|\\s*target\\s*([\\d.,]+)\\s*\\|\\s*order_id\\s*(\\S+)`, "i"),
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
    if (RE.preflightOk.test(line)) {
      out.preflight = { ok: true, reason: null };
      continue;
    }
    if ((m = line.match(RE.preflightFail))) {
      out.preflight = { ok: false, reason: m[1].trim() || null };
      continue;
    }
    if ((m = line.match(RE.order))) {
      out.notify.push({
        type: "ORDER",
        ticket_id: m[1],
        ticker: m[2].toUpperCase(),
        side: m[3].toUpperCase(),
        shares: num(m[4]),
        limit: num(m[5]),
        stop: num(m[6]),
        target: num(m[7]),
        order_id: m[8],
      });
      continue;
    }
    if ((m = line.match(RE.fill))) {
      out.notify.push({
        type: "FILL",
        ticket_id: m[1],
        ticker: m[2].toUpperCase(),
        shares: num(m[3]),
        price: num(m[4]),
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
      out.notify.push({
        type: "EXIT",
        ticker: m[1].toUpperCase(),
        shares: num(m[2]),
        price: num(m[3]),
        reason: m[4].trim(),
        pnl: num(m[5]),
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
      out.notify.push({ type: "ERROR", what: m[1].trim(), detail: m[2].trim() });
      continue;
    }
    if ((m = line.match(RE.nostop))) {
      out.notify.push({ type: "NO-STOP", ticker: m[1].toUpperCase(), detail: m[2].trim() });
      continue;
    }
  }

  out.notify = [...new Map(out.notify.map((n) => [JSON.stringify(n), n])).values()];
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

export function normalizeText(text) {
  return String(text || "")
    .replace(/\r/g, "")
    .replace(/[ \t]+/g, " ")
    .replace(/\n{2,}/g, "\n")
    .trim();
}
