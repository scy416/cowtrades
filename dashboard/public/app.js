// Renders /api/state. No build step, no dependencies.
const POLL_MS = 20000;

const $ = (sel) => document.querySelector(sel);

function h(tag, attrs = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k === "html") node.innerHTML = v;
    else node.setAttribute(k, v);
  }
  for (const kid of kids.flat()) {
    if (kid == null || kid === false) continue;
    node.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return node;
}

function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

function money(v, digits = 2) {
  if (v == null || Number.isNaN(v)) return "—";
  return `$${Number(v).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
}

function num(v) {
  if (v == null || Number.isNaN(v)) return "—";
  return Number(v).toLocaleString("en-US");
}

function pnlClass(v) {
  if (v == null || v === 0) return "muted";
  return v > 0 ? "pos" : "neg";
}

// Every timestamp the state carries is UTC. Printing it under a "SGT" heading
// showed 16:15 for a fill that happened at 00:15 SGT, so convert explicitly.
const STAMP_TZ = { ET: "America/New_York", SGT: "Asia/Singapore" };
const stampFmt = new Map();

function stamp(iso, tz) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  if (!stampFmt.has(tz)) {
    stampFmt.set(
      tz,
      new Intl.DateTimeFormat("en-CA", {
        timeZone: STAMP_TZ[tz],
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: false,
      }),
    );
  }
  const p = {};
  for (const part of stampFmt.get(tz).formatToParts(d)) {
    if (part.type !== "literal") p[part.type] = part.value;
  }
  const hour = p.hour === "24" ? "00" : p.hour;
  return `${p.year}-${p.month}-${p.day} ${hour}:${p.minute}:${p.second}`;
}

function kv(pairs) {
  const dl = h("dl", { class: "kv" });
  for (const [k, v, cls] of pairs) {
    dl.append(h("dt", { text: k }), h("dd", { class: cls || "", text: v }));
  }
  return dl;
}

function table(cols, rows) {
  if (!rows.length) return h("div", { class: "empty", text: "nothing yet" });
  const thead = h("thead", {}, h("tr", {}, cols.map((c) => h("th", { class: c.cls || "" }, c.label))));
  const tbody = h("tbody");
  for (const r of rows) {
    tbody.append(h("tr", {}, cols.map((c) => h("td", { class: c.cls || "", text: c.get(r) }))));
  }
  return h("table", {}, thead, tbody);
}

// ---------- header ----------
function renderHeader(s) {
  const dot = $("#live-dot");
  dot.className = `dot ${s.market_hours ? "live" : "closed"}`;
  $("#market-state").textContent = `${s.market_hours ? "market open" : "market closed"} · live window from ${s.live_since}`;

  const src = $("#src-pill");
  src.textContent = `live source ${s.sources.live}`;
  src.className = `pill ${s.sources.live === "none" ? "" : "ok"}`;

  const q = $("#qca-pill");
  q.textContent = `QCA ${s.sources.qca.connected ? "ok" : "down"}`;
  q.className = `pill ${s.sources.qca.connected ? "ok" : "bad"}`;
  q.title = s.sources.qca.reason || "";

  const sl = $("#slack-pill");
  sl.textContent = `Slack ${s.sources.slack.connected ? "ok" : "down"}`;
  sl.className = `pill ${s.sources.slack.connected ? "ok" : "bad"}`;
  sl.title = s.sources.slack.reason || "";

  $("#updated-pill").textContent = `updated ${s.now_sgt} · ${s.now_et}`;
  $("#stale-pill").hidden = !s.stale;

  const run = $("#run-pill");
  const runs = s.running || [];
  run.hidden = runs.length === 0;
  if (runs.length) {
    run.textContent = `running ${runs.map((r) => `${r.slot_et} slot · started ${r.started_sgt} · ${r.minutes} min`).join(" | ")}`;
    run.title = "The platform session for this slot is still working; its message has not been published yet.";
  }
}

// ---------- cards ----------
function renderPreflight(s) {
  const box = $("#card-preflight .body");
  clear(box);
  const p = s.preflight;
  const label = { ok: "OK", failed: "FAILED", unknown: "UNKNOWN", missing: "MISSING", pending: "PENDING", "n/a": "N/A" }[p.state] || p.state;
  const cls = p.state === "ok" ? "good" : ["pending", "n/a", "unknown"].includes(p.state) ? "muted" : "bad";
  box.append(
    h("div", { class: `big ${cls}`, text: label }),
    h("div", { class: "muted", text: p.reason || (p.at_sgt ? `received ${p.at_sgt}` : "") }),
    kv([
      ["at", p.at_sgt || "—"],
      ["source", p.source],
    ]),
  );
}

function renderPnl(s) {
  const box = $("#card-pnl .body");
  clear(box);
  const dp = s.pnl.day_pnl;
  box.append(
    h("div", { class: `big ${pnlClass(dp)}`, text: dp == null ? "—" : `${dp > 0 ? "+" : ""}${money(dp)}` }),
    kv([
      ["realised", `${s.pnl.realised > 0 ? "+" : ""}${money(s.pnl.realised)}`, pnlClass(s.pnl.realised)],
      ["equity", money(s.pnl.equity), ""],
      ["equity at", stamp(s.pnl.equity_at, "SGT") || "—"],
      ["basis", s.pnl.basis],
    ]),
  );
}

function renderCounts(s) {
  const box = $("#card-counts .body");
  clear(box);
  const c = s.counts;
  box.append(
    kv([
      ["runs", num(c.runs)],
      ["Quiet cycles", num(c.quiet)],
      ["Entry proposals", num(c.buys)],
      ["Submitted orders", num(c.orders)],
      ["fills", num(c.fills)],
      ["exits", num(c.exits)],
      ["last run", s.last_run_sgt || "—"],
    ]),
  );
}

function renderTimeline(s) {
  const box = $("#timeline");
  clear(box);
  if (!s.timeline.length) {
    box.append(h("div", { class: "empty", text: "no slots scheduled for today (ET)" }));
    return;
  }
  for (const t of s.timeline) {
    box.append(
      h(
        "div",
        { class: `slot ${t.state}`, title: `${t.state} · ${t.detail} · source ${t.source}` },
        h("b", { text: t.et.slice(11, 16) }),
        h("span", { text: t.state }),
      ),
    );
  }
}

// Prices keep the precision the broker reported: 347.94 and 353.137 are both
// fills, and rounding the second to 353.14 hides which print was used.
function priceText(v) {
  if (v == null || Number.isNaN(v)) return "—";
  return Number(v).toFixed(4).replace(/0+$/, "").replace(/\.$/, "");
}

function renderRoundTrips(s) {
  const box = $("#roundtrips");
  clear(box);
  const note = $("#roundtrips-note");
  const trips = s.round_trips || [];
  if (!trips.length) {
    box.append(h("div", { class: "empty", text: "no completed round trips in this window" }));
    note.textContent = "";
    return;
  }
  const tbody = h("tbody");
  for (const t of trips) {
    const closeWord = t.side === "short" ? "bought back" : "sold";
    tbody.append(
      h(
        "tr",
        {},
        h("td", { text: `${t.ticker} ${t.side} ${num(t.qty)}` }),
        h("td", { text: `${priceText(t.entry_price)} (order ${t.entry_order_id ?? "—"})` }),
        h("td", {
          class: "wrap",
          text: `${closeWord} at ${priceText(t.exit_price)}, ${t.exit_reason} (${t.exit_order_id ?? "—"})${t.extended ? " — extended hours" : ""}`,
        }),
        h("td", { class: `num ${pnlClass(t.pnl)}`, text: `${t.pnl > 0 ? "+" : ""}${money(t.pnl)}` }),
      ),
    );
  }
  tbody.append(
    h(
      "tr",
      { class: "total" },
      h("td", { text: "Day total", colspan: "3" }),
      h("td", {
        class: `num ${pnlClass(s.round_trip_total)}`,
        text: `≈ ${s.round_trip_total > 0 ? "+" : ""}${money(s.round_trip_total)} before fees`,
      }),
    ),
  );
  box.append(
    h(
      "table",
      {},
      h("thead", {}, h("tr", {}, ["Trade", "Entry", "Exit", "Realised P&L"].map((label) => h("th", { class: label === "Realised P&L" ? "num" : "" }, label)))),
      tbody,
    ),
  );
  note.textContent = "Entry and exit prices are broker fills. Realised P&L is the price difference × quantity between them; fees are not reported in any message, so the total is before fees.";
}

function renderOpenNow(s) {
  const box = $("#opennow");
  clear(box);
  const note = $("#opennow-note");
  const rows = s.open_now || [];
  if (!rows.length) {
    box.append(h("div", { class: "empty", text: "nothing open in this window" }));
    note.textContent = "";
    return;
  }
  box.append(
    table(
      [
        { label: "Trade", get: (r) => `${r.ticker} ${String(r.side || "").toLowerCase()} ${num(r.shares)}` },
        { label: "Entry", get: (r) => `${priceText(r.entry)} (order ${r.entry_order_id ?? "—"})` },
        { label: "Current stop", cls: "num", get: (r) => priceText(r.stop) },
        { label: "Target", cls: "num", get: (r) => priceText(r.target) },
        { label: "Session", get: (r) => (r.overnight ? "overnight hold" : "intraday") },
        { label: "Ticket", get: (r) => r.ticket_id || "—" },
      ],
      rows,
    ),
  );
  const src = s.positions_source;
  note.textContent = src
    ? src.kind === "guard_broker_list"
      ? `Positions from Guard's broker rebuild at ${src.at_et} · ${src.at_sgt} (${src.sources}). Stop is the latest reported level; target is the resting order at the broker.`
      : "No broker rebuild seen; reconstructed from ORDER/FILL/EXIT messages. Treat as provisional."
    : "";
  if (rows.some((r) => r.overnight)) {
    note.textContent += " Overnight hold means the position was opened on an earlier ET day; shorts are never held overnight.";
  }
}

function renderRejections(s) {
  const box = $("#rejections");
  clear(box);
  const total = s.rejections.total;
  box.append(h("div", { class: "muted", text: `${total} rejection${total === 1 ? "" : "s"} in the live window` }));
  const rules = h("div", { class: "rules" });
  for (const [rule, n] of Object.entries(s.rejections.byRule)) {
    rules.append(h("span", { class: `rule ${n ? "hit" : "zero"}`, text: `${rule} ${n}` }));
  }
  box.append(rules);
  for (const r of s.rejections.lines.slice(-5).reverse()) {
    box.append(h("div", { class: "item" }, head(r.ticker, r.rule, r.reason || "")));
  }
}

function statusClass(status) {
  if (status === "FILLED") return "pos";
  if (status === "CANCELLED") return "warn";
  return "muted";
}

function renderOrders(s) {
  const box = $("#orders");
  clear(box);
  const rows = s.orders || [];
  const el = table(
    [
      { label: "at (SGT)", get: (r) => stamp(r.at, "SGT") },
      { label: "order id", get: (r) => r.order_id || "—" },
      { label: "ticket", get: (r) => r.ticket_id || "—" },
      { label: "ticker", get: (r) => r.ticker },
      { label: "side", get: (r) => r.side },
      { label: "shares", cls: "num", get: (r) => num(r.shares) },
      { label: "limit", cls: "num", get: (r) => priceText(r.limit) },
      { label: "stop", cls: "num", get: (r) => priceText(r.stop) },
      { label: "target", cls: "num", get: (r) => priceText(r.target) },
      { label: "status", get: (r) => r.status },
      { label: "note", cls: "wrap", get: (r) => r.note || "—" },
      { label: "source", get: (r) => r.sources },
    ],
    rows,
  );
  const body = el.querySelectorAll("tbody tr");
  rows.forEach((r, i) => {
    const cells = body[i]?.querySelectorAll("td") || [];
    if (cells[9]) cells[9].className = statusClass(r.status);
  });
  box.append(el);
}

function renderFills(s) {
  clear($("#fills"));
  const rows = s.fills || [];
  const el = table(
    [
      { label: "at (SGT)", get: (r) => stamp(r.at, "SGT") },
      { label: "order id", get: (r) => r.order_id || "—" },
      { label: "ticket", get: (r) => r.ticket_id || "—" },
      { label: "ticker", get: (r) => r.ticker },
      { label: "side", get: (r) => r.side },
      { label: "shares", cls: "num", get: (r) => num(r.shares) },
      { label: "price", cls: "num", get: (r) => priceText(r.price) },
      { label: "reason", cls: "wrap", get: (r) => r.reason || "—" },
      { label: "P&L", cls: "num", get: (r) => (r.pnl == null ? "—" : `${r.pnl > 0 ? "+" : ""}${money(r.pnl)}`) },
      { label: "source", get: (r) => r.sources },
    ],
    rows,
  );
  const body = el.querySelectorAll("tbody tr");
  rows.forEach((r, i) => {
    const cells = body[i].querySelectorAll("td");
    if (cells[8]) cells[8].className = `num ${pnlClass(r.pnl)}`;
  });
  $("#fills").append(el);
}

function renderList(boxSel, items, render) {
  const box = $(boxSel);
  clear(box);
  if (!items.length) {
    box.append(h("div", { class: "empty", text: "none" }));
    return;
  }
  for (const it of items) box.append(render(it));
}

function head(...fields) {
  return h(
    "div",
    { class: "head" },
    fields.filter((f) => f != null && f !== "").map((f) => (f instanceof Node ? f : h("span", { text: String(f) }))),
  );
}

function renderErrors(s) {
  renderList("#errors", s.errors, (e) =>
    h(
      "div",
      { class: "item" },
      head(h("b", { class: "bad", text: e.type }), `${stamp(e.at, "SGT")} SGT`, `${stamp(e.at, "ET")} ET`, e.sources),
      h("div", { class: "muted", text: `${e.what || ""} ${e.detail || ""}`.trim() }),
    ),
  );
}

function renderMissed(s) {
  renderList("#missed", s.missed, (m) =>
    h(
      "div",
      { class: "item" },
      head(h("b", { class: "warn", text: "MISSED" }), m.kind, m.et, m.sgt),
      h("div", { class: "muted", text: "expected fire time with no message" }),
    ),
  );
}

function renderProposal(p) {
  const side = { BUY: "Buy stock", SHORT: "Short stock", CALL: "Buy a call", PUT: "Buy a put", HOLD: "Hold — no entry" }[p.side] || "Direction not reported";
  const outcomeClass = { Rejected: "bad", Accepted: "good" }[p.guard.outcome] || "muted";
  return h("article", { class: "proposal-card" },
    head(h("strong", { text: `${p.ticker} · ${side}` }), h("span", { class: outcomeClass, text: p.guard.outcome })),
    h("p", { class: "note", text: `${p.at_et} · ${p.at_sgt} · ${p.source}` }),
    p.contract && h("p", { text: `Contract: ${p.contract}${p.contracts != null ? ` · Quantity: ${p.contracts}` : ""}` }),
    p.prices.length > 0 && kv(p.prices.map((v) => [v.label, money(v.value, Math.max(2, Math.min(4, String(v.value).split(".")[1]?.length || 0)))])),
    p.side !== "HOLD" && p.proposed_limit == null && h("p", { class: "note", text: "Proposed entry limit: not included in the available message. Quote prices are not entry limits." }),
    h("p", {}, h("strong", { text: "Scout’s reason: " }), p.scout_reason),
    h("p", {}, h("strong", { text: "Guard’s decision: " }), p.guard.reason),
    h("p", { class: "execution", text: p.execution }),
  );
}

function renderExtra(s) {
  const expanded = new Set([...document.querySelectorAll("#extra details[open]")].map((node) => node.dataset.key));
  renderList("#extra", s.extra_runs, (r) => {
    const summary = r.summary;
    const rawKey = `raw-${r.kind}-${r.at}`;
    const holdsKey = `holds-${r.kind}-${r.at}`;
    return h("div", { class: "item run-summary" },
      head(h("strong", { text: { report: "Daily report", flatten: "Close-out check", cycle: "Scout & Guard cycle" }[r.kind] || r.kind }), r.at_et, r.at_sgt, r.source),
      h("p", { class: "overview", text: summary.overview }),
      summary.notes.length > 0 && h("ul", { class: "summary-notes" }, summary.notes.map((note) => h("li", { text: note }))),
      summary.proposals.map(renderProposal),
      summary.holds.length > 0 && h("details", { "data-key": holdsKey, open: expanded.has(holdsKey) },
        h("summary", { text: `HOLD decisions (${summary.holds.length}) — stocks Scout did not propose trading` }),
        summary.holds.map(renderProposal)),
      h("details", { "data-key": rawKey, open: expanded.has(rawKey) },
        h("summary", { text: "Original message · raw evidence" }), h("pre", { text: r.text })),
    );
  });
}

function renderTest(s) {
  $("#test-count").textContent = String(s.test.count);
  renderList("#test-runs", s.test.runs, (r) =>
    h("div", { class: "item" }, head(r.kind, `${stamp(r.at, "SGT")} SGT`, `${stamp(r.at, "ET")} ET`, r.source), h("pre", { text: r.text })),
  );
}

function renderFooter(s) {
  $("#foot-log").textContent = `log ${s.log?.path || "—"} (+${s.log?.appended_last_poll ?? 0} last poll)`;
  $("#foot-poll").textContent = `server polled ${stamp(s.generated_at, "SGT")} SGT · market ${s.market_hours ? "open" : "closed"} · ${s.minutes_since_last_run == null ? "no live run yet" : `${s.minutes_since_last_run} min since last run`}`;
}

function render(s) {
  document.title = `${s.stale ? "STALE · " : ""}Mag 7 — live trading dashboard`;
  renderHeader(s);
  renderPreflight(s);
  renderPnl(s);
  renderCounts(s);
  renderRoundTrips(s);
  renderOpenNow(s);
  renderTimeline(s);
  renderRejections(s);
  renderOrders(s);
  renderFills(s);
  renderErrors(s);
  renderMissed(s);
  renderExtra(s);
  renderTest(s);
  renderFooter(s);
}

// ---------- wiring ----------
let failures = 0;

async function tick() {
  try {
    const res = await fetch(`/api/state?t=${Date.now()}`, { cache: "no-store" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    render(await res.json());
    failures = 0;
  } catch (err) {
    failures += 1;
    $("#updated-pill").textContent = `fetch failed (${failures}) — ${err.message}`;
    $("#stale-pill").hidden = false;
  }
}

document.querySelectorAll(".tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t === tab));
    $("#tab-live").hidden = tab.dataset.tab !== "live";
    $("#tab-test").hidden = tab.dataset.tab !== "test";
  });
});

$("#refresh").addEventListener("click", async () => {
  $("#updated-pill").textContent = "refreshing…";
  await fetch("/api/refresh", { method: "POST" }).catch(() => {});
  await tick();
});

tick();
setInterval(tick, POLL_MS);
