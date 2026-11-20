// Primary source: the Qoder Cloud Agents API, read-only.
// Lists Coordinator sessions from the live window and reads each session's
// event stream. The PAT is only ever used in the Authorization header.
import { toDate } from "./clock.mjs";
import { isRunPayload, parseRun, runKind } from "./parse.mjs";

const TIMEOUT_MS = 12000;

async function get(url, token) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    return await fetch(url, {
      headers: { Authorization: `Bearer ${token}`, Accept: "application/json" },
      signal: controller.signal,
    });
  } finally {
    clearTimeout(timer);
  }
}

function sessionTime(s) {
  return toDate(s.created_at || s.updated_at);
}

// Session events never change once a session is idle, so they are cached.
export function createCache() {
  return new Map();
}

export async function fetchQcaRuns({ baseUrl, token, templateId, since, log, cache = new Map() }) {
  if (!token) return { connected: false, reason: "no PAT in .env", runs: [], sessions: [] };
  const base = String(baseUrl || "").replace(/\/$/, "");
  const runs = [];
  try {
    const listUrl = `${base}/sessions?limit=100&template_id=${encodeURIComponent(templateId)}`;
    const res = await get(listUrl, token);
    if (!res.ok) {
      const body = await res.text().catch(() => "");
      let code = null;
      try {
        code = JSON.parse(body)?.code ?? null;
      } catch {
        code = null;
      }
      return {
        connected: false,
        status: res.status,
        reason: `HTTP ${res.status}${code ? ` ${code}` : ""} from ${listUrl.replace(base, "")}`,
        runs: [],
        sessions: [],
      };
    }
    const sessions = (await res.json()).data || [];
    const recent = sessions.filter((s) => sessionTime(s) >= since);
    log?.(`qca: ${sessions.length} sessions, ${recent.length} inside the live window`);

    // A session that is still running has not published a message yet. The
    // panel needs the list itself, not just the parsed runs, to tell a cycle in
    // flight apart from one that never fired.
    const liveSessions = recent.map((s) => ({ id: s.id, created_at: s.created_at, status: s.status }));

    for (const s of recent) {
      const at = sessionTime(s);
      const cached = cache.get(s.id);
      if (cached && (cached.status === "idle" || cached.final)) {
        runs.push(...cached.runs);
        continue;
      }
      const evRes = await get(`${base}/sessions/${s.id}/events?limit=100`, token);
      if (!evRes.ok) {
        cache.set(s.id, { status: s.status, final: false, runs: [] });
        runs.push({
          source: "qca",
          id: `qca:${s.id}:events`,
          at: at.toISOString(),
          session_id: s.id,
          run_id: s.metadata?.run_id ?? null,
          schedule_id: s.metadata?.schedule_id ?? null,
          title: s.title || "",
          parse: null,
          error: `events HTTP ${evRes.status}`,
        });
        continue;
      }
      const events = (await evRes.json()).data || [];
      const messages = events.filter((e) => e.type === "agent.message" && Array.isArray(e.content));
      const guardMessages = events.filter(
        (e) => e.type === "agent.thread_message_received" && e.from_template_name === "Guard",
      );
      const usage = events.find((e) => e.type === "session.usage");

      let chosen = null;
      let chosenParsed = null;
      let choseGuard = false;
      for (const m of messages) {
        const text = m.content.map((c) => c.text || "").join("\n");
        const parsed = parseRun(text);
        if (isRunPayload(parsed)) {
          chosen = text;
          chosenParsed = parsed;
        }
      }
      if (!chosen) {
        for (const m of guardMessages) {
          const text = (m.content || []).map((c) => c.text || "").join("\n");
          const parsed = parseRun(text);
          if (isRunPayload(parsed)) {
            chosen = text;
            chosenParsed = parsed;
            choseGuard = true;
          }
        }
      }
      if (!chosen) {
        cache.set(s.id, { status: s.status, final: s.status === "idle", runs: [] });
        continue;
      }

      const entry = {
        source: "qca",
        id: `qca:${s.id}`,
        at: at.toISOString(),
        session_id: s.id,
        run_id: s.metadata?.run_id ?? null,
        schedule_id: s.metadata?.schedule_id ?? null,
        title: s.title || "",
        status: s.status || null,
        credits: usage?.total_credits ?? s.usage?.total_credits ?? null,
        via_guard_raw: choseGuard,
        text: chosen,
        parse: chosenParsed,
        kind: runKind(chosenParsed),
      };
      cache.set(s.id, { status: s.status, final: s.status === "idle", runs: [entry] });
      runs.push(entry);
    }
    return { connected: true, runs, sessions: liveSessions };
  } catch (err) {
    return {
      connected: false,
      reason: err.name === "AbortError" ? "request timed out" : `request failed: ${err.message}`,
      runs,
      sessions: [],
    };
  }
}
