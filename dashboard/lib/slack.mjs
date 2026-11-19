// Second source: the Slack conversation every run posts to.
// Read-only conversations.history with the bot token.
import { isRunPayload, parseRun, runKind } from "./parse.mjs";

const TIMEOUT_MS = 12000;

export async function fetchSlackRuns({ token, channelId, since, log }) {
  if (!token) return { connected: false, reason: "no SLACK_BOT_TOKEN in .env", runs: [] };
  if (!channelId) return { connected: false, reason: "no channel id", runs: [] };
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    const oldest = Math.floor(since.getTime() / 1000);
    const url = `https://slack.com/api/conversations.history?channel=${encodeURIComponent(channelId)}&oldest=${oldest}&limit=200`;
    const res = await fetch(url, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, Accept: "application/json" },
      signal: controller.signal,
    });
    const body = await res.json().catch(() => ({}));
    if (!body.ok) {
      return {
        connected: false,
        reason: `slack ${body.error || `HTTP ${res.status}`}`,
        needed: body.needed || null,
        runs: [],
      };
    }
    const runs = [];
    for (const m of body.messages || []) {
      if (!m.bot_id && !m.subtype) continue; // skip human chatter
      const text = m.text || "";
      const parsed = parseRun(text);
      if (!isRunPayload(parsed)) continue;
      runs.push({
        source: "slack",
        id: `slack:${m.ts}`,
        at: new Date(Number(m.ts) * 1000).toISOString(),
        session_id: null,
        run_id: null,
        schedule_id: null,
        title: "",
        text,
        parse: parsed,
        kind: runKind(parsed),
      });
    }
    log?.(`slack: ${(body.messages || []).length} messages, ${runs.length} run payloads`);
    return { connected: true, runs };
  } catch (err) {
    return {
      connected: false,
      reason: err.name === "AbortError" ? "request timed out" : `request failed: ${err.message}`,
      runs: [],
    };
  } finally {
    clearTimeout(timer);
  }
}
