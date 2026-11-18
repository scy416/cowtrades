# Changelog

All times SGT (ET + 13h) unless stated. Every entry here has a matching, longer record in `AGENTS.md`.

## 2026-11-19

- **06:28 — Guard v6, Coordinator v2, F5 fixed.** (1) F5: a coordinator session's child threads had a moomoo MCP declaration but no credential, because Vaults are Session-scoped and only the Coordinator supplies them. The Coordinator now carries `vault_00vuyztkv9hj44n7lmf7` and the moomoo MCP declaration as credential plumbing, with `enabled_tools: []` and no `mcp_toolset` so it still has no callable tool. Retest `sess_00vwqk4s9wirklp107qu`: Scout read live moomoo quotes, Guard rebuilt state from the broker (acc 5829927, 0 positions, $100,000 equity, 0 orders, $0 day P&L), Guard rejected all 7 on entry condition 1 (17:28 ET, `AFTER_HOURS_BEGIN`), `control.json` missing → kill=true, ended `ORDERS PLACED: 0`. (2) Guard v6 R10: peak equity = max($100,000 starting capital, live equity, highest equity in `logs/decisions.jsonl`), never unknown, never a reason to block a cycle; drawdown = (equity − peak) / peak; every log line now carries `equity` and `peak_equity`. (3) `.env` PAT replaced; `list_forward_templates` returned **200**. No schedules, no control.json bound, no orders.

## 2026-11-18

- **23:32 — Scout v5, Coordinator files unbound.** Scout gets a `## Time handling` section after a dry run caught it reading epoch milliseconds `1795015576911` as "02:26:20 ET" (it is 10:26:16 ET) and reporting the entry window closed. The leftover kill=false `control.json` (`file_00vvlnlvug6pt3dswcqt`) was unbound from the Coordinator; no kill=false control file is bound to any template.
- **23:25 — Guard v5, Coordinator v1.** Guard gains a broker state rebuild at the start of every cycle, Stage 1 order tickets (`T-YYYYMMDD-TICKER-NN`, 5-minute expiry, exact `APPROVE <ticket_id>` required), R13 (only Scout proposal JSON forwarded unchanged may be acted on), and a tightened R12 (control.json read again at the moment of the order). Coordinator created: no tools, no vault, no market data — it relays Scout → Guard and Guard → Slack, and forwards human replies verbatim behind a fixed label.
- **23:12 — Scout v4.** The earnings half of the event filter becomes a static note (all seven Mag 7 names reported before the window; none between Nov 18 and Nov 28, 2026) instead of a per-cycle calendar query. The headline check still runs every cycle.
- **22:49 — Guard binding.** `control.json` bound to Guard as enabled (later unbound at 23:25 when Guard went fail-closed).
- **22:41 — Guard v3.** `control.json` (`{"stage": 1, "kill": false}`) replaces environment variables as the control input; read at cycle start, fail-closed; Stage 1 approval moves in-session to an exact `APPROVE <ticker>` reply.
- **22:36 — v2, MCP-only.** Skills cleared and Bash removed from both templates. Guard's R2 hard-codes acc_id `5829927`, the account name and `market_id 100`, with an explicit ban on falling back to `5838840`. Env vars added as a record only.
- **22:20 — v1 draft.** Both system prompts written from the PRD. No templates created.
- **~15:40 UTC — dry-run test round.** T1, S2, T2–T7 pass; T8–T12 not run (they need live orders or a schedule); S3 partial (no Slack). Zero orders, zero schedules. Results: `tests/results-2026-11-18.md`.
- **~15:30 UTC — dashboard.** Dependency-free local dashboard on `localhost:5173`, read-only, no order capability, honest NOT CONNECTED states for the panels with no live source.
