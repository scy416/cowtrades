// Local, read-only dashboard server.
// Reads the PAT from .env on the server only. The token is never logged,
// never echoed in an API response and never sent to the browser.

import { createServer } from "node:http";
import { readFile, stat } from "node:fs/promises";
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join, extname, normalize } from "node:path";

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO = join(__dirname, "..");
const PUBLIC = join(__dirname, "public");
const PORT = Number(process.env.PORT || 5173);

// ---------- .env (server-side only) ----------
function loadEnv() {
  const candidates = [join(REPO, ".env"), join(__dirname, ".env")];
  for (const p of candidates) {
    if (!existsSync(p)) continue;
    const text = readFileSync(p, "utf8");
    for (const raw of text.split(/\r?\n/)) {
      const line = raw.trim();
      if (!line || line.startsWith("#")) continue;
      const eq = line.indexOf("=");
      if (eq === -1) continue;
      const key = line.slice(0, eq).trim();
      let val = line.slice(eq + 1).trim();
      if ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'"))) {
        val = val.slice(1, -1);
      }
      if (!(key in process.env)) process.env[key] = val;
    }
  }
}

loadEnv();

const PAT = process.env.PAT || "";
const QCA_BASE = process.env.QCA_BASE_URL || "https://api.qoder.com/api/v1/cloud";
const QCA_SESSIONS_PATH = process.env.QCA_SESSIONS_PATH || "/sessions";
const QCA_TIMEOUT_MS = 6000;

// ---------- readers ----------
async function readJson(p, fallback = null) {
  try {
    return JSON.parse(await readFile(p, "utf8"));
  } catch {
    return fallback;
  }
}

async function readJsonl(p) {
  try {
    const text = await readFile(p, "utf8");
    const out = [];
    for (const line of text.split(/\r?\n/)) {
      const t = line.trim();
      if (!t) continue;
      try {
        out.push(JSON.parse(t));
      } catch {
        out.push({ _unparsed: t.slice(0, 200) });
      }
    }
    return out;
  } catch {
    return [];
  }
}

function countByRule(decisions) {
  const counts = {};
  for (let i = 1; i <= 12; i += 1) counts[`R${i}`] = 0;
  counts.R13 = 0;
  counts.other = 0;
  for (const d of decisions) {
    if (String(d.action || "").toUpperCase() !== "REJECT") continue;
    const rule = String(d.rule || "").toUpperCase();
    if (rule in counts) counts[rule] += 1;
    else counts.other += 1;
  }
  return counts;
}

async function qcaSessions() {
  if (!PAT) {
    return { connected: false, reason: "no PAT in .env" };
  }
  const url = QCA_BASE.replace(/\/$/, "") + QCA_SESSIONS_PATH;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), QCA_TIMEOUT_MS);
  try {
    const res = await fetch(url, {
      headers: { Authorization: `Bearer ${PAT}`, Accept: "application/json" },
      signal: controller.signal,
    });
    const body = await res.text();
    if (!res.ok) {
      return {
        connected: false,
        status: res.status,
        reason: `HTTP ${res.status} from ${QCA_SESSIONS_PATH}`,
        hint: "The session list path is not confirmed for this API; set QCA_SESSIONS_PATH in .env.",
      };
    }
    let parsed;
    try {
      parsed = JSON.parse(body);
    } catch {
      return { connected: false, status: res.status, reason: "response was not JSON" };
    }
    const rows = parsed?.data ?? parsed?.items ?? parsed?.sessions ?? [];
    return {
      connected: true,
      count: Array.isArray(rows) ? rows.length : 0,
      sessions: Array.isArray(rows)
        ? rows.slice(0, 12).map((s) => ({
            id: s.id ?? s.session_id ?? null,
            title: s.title ?? "",
            status: s.status ?? "",
            agent: s.template?.name ?? s.agent_name ?? "",
            model: s.template?.model?.id ?? null,
            updated_at: s.updated_at ?? null,
            credits: s.usage?.total_credits ?? null,
          }))
        : [],
    };
  } catch (err) {
    return {
      connected: false,
      reason: err.name === "AbortError" ? "request timed out" : "request failed",
    };
  } finally {
    clearTimeout(timer);
  }
}

async function overview() {
  const decisions = await readJsonl(join(REPO, "logs", "decisions.jsonl"));
  const lock = await readJson(join(__dirname, "data", "lock.status.json"));
  const account = await readJson(join(__dirname, "data", "account.snapshot.json"));
  const equitySamples = await readJson(join(__dirname, "data", "equity.samples.json"), null);
  const qca = await qcaSessions();

  return {
    generated_at: new Date().toISOString(),
    lock: lock ?? { state: "unknown" },
    account: account ?? { connected: false },
    equity: equitySamples ?? { samples: [] },
    decisions,
    ruleCounts: countByRule(decisions),
    qca,
    sources: {
      decisions: "logs/decisions.jsonl",
      lock: "dashboard/data/lock.status.json",
      account: account ? "dashboard/data/account.snapshot.json" : null,
      qca: qca.connected ? `${QCA_BASE}${QCA_SESSIONS_PATH}` : null,
    },
  };
}

// ---------- http ----------
const MIME = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
};

const server = createServer(async (req, res) => {
  const url = new URL(req.url, `http://localhost:${PORT}`);

  if (url.pathname === "/api/overview") {
    try {
      const data = await overview();
      res.writeHead(200, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
      res.end(JSON.stringify(data));
    } catch {
      res.writeHead(500, { "content-type": "application/json" });
      res.end(JSON.stringify({ error: "overview failed" }));
    }
    return;
  }

  const rel = url.pathname === "/" ? "/index.html" : url.pathname;
  const file = normalize(join(PUBLIC, rel));
  if (!file.startsWith(PUBLIC)) {
    res.writeHead(403).end("forbidden");
    return;
  }
  try {
    await stat(file);
    const body = await readFile(file);
    res.writeHead(200, { "content-type": MIME[extname(file)] || "application/octet-stream" });
    res.end(body);
  } catch {
    res.writeHead(404, { "content-type": "text/plain" }).end("not found");
  }
});

server.listen(PORT, "127.0.0.1", () => {
  console.log(`dashboard: http://localhost:${PORT}`);
  console.log(`PAT loaded server-side: ${PAT ? "yes" : "no"} (value never printed)`);
});
