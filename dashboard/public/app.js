// Read-only dashboard renderer. No order capability of any kind.

const DEMO = new URLSearchParams(location.search).get("demo") === "1";

const $ = (id) => document.getElementById(id);

function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function money(v) {
  if (typeof v !== "number" || !Number.isFinite(v)) return "—";
  return "$" + v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function pct(v) {
  if (typeof v !== "number" || !Number.isFinite(v)) return "—";
  return (v > 0 ? "+" : "") + v.toFixed(2) + "%";
}

function badge(el, text, kind) {
  el.textContent = text;
  el.className = "badge" + (kind ? " " + kind : "");
}

function stat(k, v, cls = "") {
  return `<div class="stat"><div class="k">${esc(k)}</div><div class="v ${cls}">${v}</div></div>`;
}

function emptyBox(text) {
  return `<div class="empty">${text}</div>`;
}

function notConnected(why) {
  return emptyBox(`<b>NOT CONNECTED</b><br />${why}`);
}

// ---------- banner ----------
function renderBanner(lock) {
  const el = $("banner");
  const state = String(lock?.state || "unknown").toLowerCase();
  if (state === "locked") {
    el.className = "banner locked";
    el.innerHTML = `TRADING LOCKED — Guard is fail-closed<small>${esc(lock.reason || "control.json blocks orders")} · stage ${esc(lock.stage ?? "?")} · checked ${esc(lock.checked_at || "—")}</small>`;
  } else if (state === "unlocked") {
    el.className = "banner unlocked";
    el.innerHTML = `TRADING UNLOCKED<small>${esc(lock.reason || "control.json allows orders")} · stage ${esc(lock.stage ?? "?")} · checked ${esc(lock.checked_at || "—")}</small>`;
  } else {
    el.className = "banner unknown";
    el.innerHTML = `TRADING STATE UNKNOWN — treat as locked<small>${esc(lock?.reason || "no dashboard/data/lock.status.json")}</small>`;
  }
}

// ---------- account ----------
function renderAccount(account) {
  const box = $("account");
  const note = $("account-note");
  const b = $("account-badge");
  const a = DEMO ? demoAccount() : account;

  if (!a || a.connected !== true) {
    badge(b, "not connected", "warn");
    box.innerHTML = AFacts();
    note.textContent = a?.note || "No account snapshot in dashboard/data/account.snapshot.json.";
    return;
  }

  badge(b, DEMO ? "DEMO" : "snapshot", DEMO ? "demo" : "ok");
  const eq = a.equity;
  const peak = a.peak_equity;
  const dd = typeof eq === "number" && typeof peak === "number" && peak > 0 ? ((eq - peak) / peak) * 100 : null;

  box.innerHTML = [
    stat("equity", money(eq)),
    stat("cash", money(a.cash)),
    stat("day P&L", money(a.day_pnl), (a.day_pnl || 0) < 0 ? "neg" : (a.day_pnl || 0) > 0 ? "pos" : ""),
    stat("drawdown from peak", dd === null ? "—" : pct(dd), dd !== null && dd < 0 ? "neg" : ""),
  ].join("");

  const acct = a.account || {};
  const bits = [];
  if (acct.acc_id) bits.push(`acc_id ${acct.acc_id}`);
  if (acct.name) bits.push(esc(acct.name));
  if (acct.market_id) bits.push(`market_id ${acct.market_id}`);
  note.innerHTML =
    (bits.length ? bits.join(" · ") + "<br />" : "") +
    `${esc(a.source || "")}${a.observed_at ? " · observed " + esc(a.observed_at) : ""}` +
    (a.note ? `<br />${esc(a.note)}` : "");
}

function AFacts() {
  return [
    stat("equity", "—"),
    stat("cash", "—"),
    stat("day P&L", "—"),
    stat("drawdown from peak", "—"),
  ].join("");
}

// ---------- today ----------
function renderToday(account) {
  const a = DEMO ? demoAccount() : account;
  const b = $("today-badge");
  if (!a || a.connected !== true) {
    badge(b, "not connected", "warn");
    $("today").innerHTML = AFacts();
    return;
  }
  badge(b, DEMO ? "DEMO" : "snapshot", DEMO ? "demo" : "ok");
  $("today").innerHTML = [
    stat("positions", String(Array.isArray(a.positions) ? a.positions.length : "—")),
    stat("open orders", String(Array.isArray(a.open_orders) ? a.open_orders.length : "—")),
    stat("orders used today", `${a.orders_today ?? "—"} / 20`),
    stat("entries today", String(a.entries_today ?? "—")),
  ].join("");
}

// ---------- equity curve ----------
function renderCurve(equity) {
  const box = $("curve");
  const samples = (DEMO ? demoEquity() : equity?.samples) || [];
  if (samples.length < 2) {
    box.innerHTML = notConnected(
      `only ${samples.length} equity sample(s) on record. A live equity feed is not wired: the dashboard reads committed JSON, and Guard has not written a series. See docs/README for how samples are appended.`
    );
    return;
  }
  const vals = samples.map((s) => Number(s.equity)).filter(Number.isFinite);
  const min = Math.min(...vals);
  const max = Math.max(...vals);
  const pad = (max - min) * 0.1 || 1;
  const lo = min - pad;
  const hi = max + pad;
  const W = 900;
  const H = 120;
  const x = (i) => (i / Math.max(1, vals.length - 1)) * W;
  const y = (v) => H - ((v - lo) / (hi - lo)) * H;
  const d = vals.map((v, i) => `${i === 0 ? "M" : "L"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  box.innerHTML = `
    <svg class="spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="equity curve">
      <line class="axis" x1="0" y1="${y(lo).toFixed(1)}" x2="${W}" y2="${y(lo).toFixed(1)}" />
      <path class="line" d="${d}" />
    </svg>
    <div class="muted" style="display:flex;justify-content:space-between;margin-top:6px">
      <span class="mono">${esc(samples[0].ts || "")}</span>
      <span class="mono">low ${money(min)} · high ${money(max)} · last ${money(vals[vals.length - 1])}</span>
      <span class="mono">${esc(samples[samples.length - 1].ts || "")}</span>
    </div>`;
}

// ---------- rejections by rule ----------
function renderRules(counts) {
  const box = $("rules");
  const entries = Object.entries(counts || {});
  const total = entries.reduce((n, [, v]) => n + (v || 0), 0);
  if (!total) {
    box.innerHTML = emptyBox("No rejections logged yet. Counts populate from <b>REJECT</b> lines in logs/decisions.jsonl.");
    return;
  }
  const max = Math.max(...entries.map(([, v]) => v || 0));
  box.innerHTML = entries
    .map(
      ([rule, v]) => `<div class="rule-row"><span>${esc(rule)}</span><span class="bar"><i style="width:${max ? ((v || 0) / max) * 100 : 0}%"></i></span><span class="n">${v || 0}</span></div>`
    )
    .join("");
}

// ---------- positions / orders ----------
function renderPositions(account) {
  const a = DEMO ? demoAccount() : account;
  const b = $("positions-badge");
  const box = $("positions");
  if (!a || a.connected !== true) {
    badge(b, "not connected", "warn");
    box.innerHTML = notConnected("no account snapshot; live positions need the Moomoo MCP, which is not reachable from this server.");
    return;
  }
  badge(b, DEMO ? "DEMO" : "snapshot", DEMO ? "demo" : "ok");
  const pos = a.positions || [];
  if (!pos.length) {
    box.innerHTML = emptyBox("No open positions.");
    return;
  }
  box.innerHTML = table(["Symbol", "Qty", "Avg cost", "Last", "P&amp;L"], pos.map((p) => [p.symbol, p.qty, money(p.cost), money(p.last), money(p.pnl)]));
}

function renderOrders(account) {
  const a = DEMO ? demoAccount() : account;
  const b = $("orders-badge");
  const box = $("orders");
  if (!a || a.connected !== true) {
    badge(b, "not connected", "warn");
    box.innerHTML = notConnected("no account snapshot; live open orders need the Moomoo MCP, which is not reachable from this server.");
    return;
  }
  badge(b, DEMO ? "DEMO" : "snapshot", DEMO ? "demo" : "ok");
  const oo = a.open_orders || [];
  if (!oo.length) {
    box.innerHTML = emptyBox("No open orders.");
    return;
  }
  box.innerHTML = table(["Symbol", "Side", "Qty", "Type", "Limit", "Status"], oo.map((o) => [o.symbol, o.side, o.qty, o.type, money(o.limit), o.status]));
}

function table(head, rows) {
  return `<div class="table-wrap"><table><thead><tr>${head.map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>${rows
    .map((r) => `<tr>${r.map((c) => `<td class="mono">${c == null ? "—" : isHtml(c) ? c : esc(c)}</td>`).join("")}</tr>`)
    .join("")}</tbody></table></div>`;
}

function isHtml(v) {
  return typeof v === "string" && v.startsWith("<span");
}

// ---------- agents ----------
function renderAgents(qca) {
  const b = $("qca-badge");
  const box = $("agents");
  if (!qca || !qca.connected) {
    badge(b, "not connected", "warn");
    box.innerHTML = notConnected(
      `${esc(qca?.reason || "Qoder Cloud API not reachable")}${qca?.hint ? "<br />" + esc(qca.hint) : ""}`
    );
    return;
  }
  badge(b, `${qca.count} sessions`, "ok");
  const list = qca.sessions || [];
  if (!list.length) {
    box.innerHTML = emptyBox("Connected, but the API returned no sessions.");
    return;
  }
  box.innerHTML = `<div class="agents-list">${list
    .map(
      (s) => `<div class="agent-row"><div class="name">${esc(s.agent || s.title || s.id || "session")}</div>
      <div class="meta">${esc(s.status || "?")} · ${esc(s.updated_at || "no timestamp")}</div>
      <div class="meta">${esc(s.id || "")}</div></div>`
    )
    .join("")}</div>`;
}

// ---------- decision log ----------
function renderLog(decisions) {
  const b = $("log-badge");
  const tbody = document.querySelector("#log tbody");
  const rows = (decisions || []).slice(-80).reverse();
  if (!rows.length) {
    badge(b, "empty", "warn");
    tbody.innerHTML = `<tr><td colspan="7" class="mono">No decisions logged yet. logs/decisions.jsonl is empty.</td></tr>`;
    return;
  }
  badge(b, `${decisions.length} lines`, "ok");
  tbody.innerHTML = rows
    .map((d) => {
      const action = String(d.action || "").toUpperCase();
      const cls = /^(BUY|APPROVE)$/.test(action) ? "buy" : /^(REJECT|EXIT)$/.test(action) ? "reject" : /^(ORDER|FILL|STOP)$/.test(action) ? "order" : "hold";
      const t = d.time_utc || d.cycle_id || d.ts || "";
      const reason = d.reason || d.note || "";
      const dry = d.dry_run ? ' <span class="pill hold">dry-run</span>' : "";
      return `<tr>
        <td class="mono">${esc(t)}</td>
        <td>${esc(d.agent || "")}</td>
        <td class="mono">${esc(d.ticker || "")}</td>
        <td><span class="pill ${cls}">${esc(action)}</span>${dry}</td>
        <td class="mono">${esc(d.rule || "")}</td>
        <td class="mono">${esc(d.ticket_id || d.order_id || "")}</td>
        <td>${esc(reason)}</td>
      </tr>`;
    })
    .join("");
}

// ---------- demo fixtures (only when ?demo=1, always badged DEMO) ----------
function demoAccount() {
  return {
    connected: true,
    demo: true,
    equity: 100000,
    cash: 100000,
    day_pnl: 0,
    peak_equity: 100000,
    positions: [],
    open_orders: [],
    orders_today: 0,
    entries_today: 0,
    account: { acc_id: "5829927", name: "Moomoo x Qoder AI Paper Trading Agent Challenge", market_id: 100 },
    source: "DEMO fixture rendered locally",
    observed_at: "—",
    note: "Layout preview only. Nothing here comes from a broker.",
  };
}

function demoEquity() {
  return [
    { ts: "2026-11-18T13:30:00Z", equity: 100000 },
    { ts: "2026-11-18T14:30:00Z", equity: 100050 },
    { ts: "2026-11-18T15:30:00Z", equity: 100000 },
  ];
}

// ---------- boot ----------
async function load() {
  $("refresh").disabled = true;
  try {
    const res = await fetch("/api/overview", { cache: "no-store" });
    const data = await res.json();
    renderBanner(data.lock);
    renderAccount(data.account);
    renderToday(data.account);
    renderCurve(data.equity);
    renderRules(data.ruleCounts);
    renderPositions(data.account);
    renderOrders(data.account);
    renderAgents(data.qca);
    renderLog(data.decisions);
    $("generated").textContent = "generated " + data.generated_at + (DEMO ? " · DEMO MODE" : "");
  } catch (err) {
    $("generated").textContent = "failed to load /api/overview";
    $("banner").className = "banner unknown";
    $("banner").textContent = "Dashboard could not reach its own API. Is server.mjs running?";
  } finally {
    $("refresh").disabled = false;
  }
}

$("refresh").addEventListener("click", load);
load();
