// Local, read-only dashboard server for the live trading window.
//
// Sources (both read-only):
//   QCA   — Qoder Cloud Agents API, Coordinator sessions and their events (PAT)
//   Slack — conversations.history on the channel every run posts to (bot token)
// Secrets are read from .env server-side only; they are never logged, echoed in
// an API response, or written to disk by this process.
import { createServer } from "node:http";
import { readFile, stat } from "node:fs/promises";
import { fileURLToPath, pathToFileURL } from "node:url";
import { dirname, join, extname, normalize } from "node:path";

import { loadEnv } from "./lib/env.mjs";
import { fmtET, fmtSGT, toDate } from "./lib/clock.mjs";
import { createCache, fetchQcaRuns } from "./lib/qca.mjs";
import { fetchSlackRuns } from "./lib/slack.mjs";
import { appendRuns } from "./lib/store.mjs";
import { buildState } from "./lib/state.mjs";
import { LIVE_SINCE_ISO } from "./lib/schedules.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO = join(__dirname, "..");
const PUBLIC = join(__dirname, "public");

const env = loadEnv([join(REPO, ".env"), join(__dirname, ".env")]);

const PORT = Number(process.env.PORT || env.PORT || 5173);
const POLL_MS = Number(process.env.DASH_POLL_MS || 60000);
const PAT = env.PAT || "";
const QCA_BASE = process.env.QCA_BASE_URL || env.QCA_BASE_URL || "https://api.qoder.com/api/v1/forward";
const QCA_TEMPLATE_ID = env.QCA_TEMPLATE_ID || "tmpl_5394b0ccf0c5de70b541ed70";
const SLACK_BOT_TOKEN = env.SLACK_BOT_TOKEN || "";
const SLACK_CHANNEL_ID = env.SLACK_CHANNEL_ID || "C0CKNNTBD6C";
const LOG_PATH = process.env.DASH_LOG_PATH || join(REPO, "logs", "decisions.jsonl");
const TRAILING_HISTORY = toDate("2026-11-18T00:00:00Z"); // test/dry-run lines, shown in the TEST tab only

const eventCache = createCache();
let state = null;
let polling = false;
let lastPollIso = null;
let lastError = null;

function log(msg) {
  console.log(`[${fmtSGT(new Date())}] ${msg}`);
}

async function poll() {
  if (polling) return;
  polling = true;
  const started = Date.now();
  try {
    const [qca, slack] = await Promise.all([
      fetchQcaRuns({
        baseUrl: QCA_BASE,
        token: PAT,
        templateId: QCA_TEMPLATE_ID,
        since: TRAILING_HISTORY,
        cache: eventCache,
        log,
      }),
      fetchSlackRuns({
        token: SLACK_BOT_TOKEN,
        channelId: SLACK_CHANNEL_ID,
        since: TRAILING_HISTORY,
        log,
      }),
    ]);

    const cutoff = toDate(LIVE_SINCE_ISO);
    const all = [...(qca.runs || []), ...(slack.runs || [])];
    const live = all.filter((r) => toDate(r.at) >= cutoff && r.parse);
    const test = all.filter((r) => toDate(r.at) < cutoff && r.parse);

    let appended = 0;
    try {
      appended = appendRuns(LOG_PATH, live);
    } catch (err) {
      log(`log append failed: ${err.message}`);
    }

    state = buildState({ liveRuns: live, testRuns: test, qca, slack, now: new Date() });
    state.polled_at = new Date().toISOString();
    state.log = { path: LOG_PATH.replace(REPO, "."), appended_last_poll: appended };
    lastPollIso = state.polled_at;
    lastError = null;
    log(
      `poll ${Date.now() - started}ms | qca ${qca.connected ? "ok" : `down (${qca.reason})`} ${live.length} live runs | slack ${slack.connected ? "ok" : `down (${slack.reason})`} ${slack.runs?.length ?? 0} payloads | appended ${appended}`,
    );
  } catch (err) {
    lastError = err.message;
    log(`poll failed: ${err.message}`);
  } finally {
    polling = false;
  }
}

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
};

function sendJson(res, code, body) {
  res.writeHead(code, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
  res.end(JSON.stringify(body));
}

const server = createServer(async (req, res) => {
  const url = new URL(req.url, `http://localhost:${PORT}`);

  if (url.pathname === "/api/state") {
    if (!state) await poll();
    if (!state) {
      sendJson(res, 503, { error: "no state yet", detail: lastError });
      return;
    }
    sendJson(res, 200, state);
    return;
  }

  if (url.pathname === "/api/refresh" && req.method === "POST") {
    await poll();
    sendJson(res, 200, { ok: true, polled_at: lastPollIso, error: lastError });
    return;
  }

  if (url.pathname === "/api/health") {
    sendJson(res, 200, {
      ok: true,
      polled_at: lastPollIso,
      poll_ms: POLL_MS,
      qca_token: PAT ? "set" : "missing",
      slack_token: SLACK_BOT_TOKEN ? "set" : "missing",
      now_sgt: fmtSGT(new Date()),
      now_et: fmtET(new Date()),
    });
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
    res.writeHead(200, {
      "content-type": MIME[extname(file)] || "application/octet-stream",
      "cache-control": "no-store",
    });
    res.end(body);
  } catch {
    res.writeHead(404, { "content-type": "text/plain" }).end("not found");
  }
});

server.listen(PORT, "127.0.0.1", async () => {
  log(`dashboard: http://localhost:${PORT}`);
  log(`QCA ${QCA_BASE} | PAT ${PAT ? "set" : "MISSING"} (value never printed)`);
  log(`Slack channel ${SLACK_CHANNEL_ID} | bot token ${SLACK_BOT_TOKEN ? "set" : "MISSING"}`);
  log(`live window starts ${LIVE_SINCE_ISO} | log ${LOG_PATH}`);
  await poll();
});

const timer = setInterval(poll, POLL_MS);
timer.unref?.();

const shutdown = () => {
  log("shutting down");
  server.close(() => process.exit(0));
};
process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);
