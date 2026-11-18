# Scout & Guard — Mag 7 paper-trading agents

Three Qoder Cloud Agents that trade the Magnificent 7 in a **competition paper account**, using one rule: a long-only breakout from the first 30 minutes of trading. Scout proposes, Guard decides and executes, and a Coordinator carries the messages and talks to Slack. Nothing reaches the broker without passing Guard, and Guard is currently fail-closed: it cannot place an order at all until a human unlocks it.

Long only, cash only, US regular hours only, flat by the close every day. **No real money is involved.**

## Architecture

```
        Slack  ──approvals, verdicts, tickets──  Coordinator  (template tmpl_5394b0ccf0c5de70b541ed70)
                                                    │      no tools, no vault, no market data
                            ┌───────────────────────┴───────────────────────┐
                            │ ask for proposals                             │ pass JSON unchanged
                            ▼                                               ▼
                        Scout  (tmpl_c772eb25…)                        Guard  (tmpl_08f3a72a…)
                        read-only proposer                             risk gate + executor
                        R1–R13, entry checklist                        R1–R13, tickets, orders
                            │                                               │
                            └──────────────┬────────────────────────────────┘
                                           ▼
                                   Moomoo MCP  (https://mcp.moomoo.com/mcp)
                                   vault-bound, acc 5829927 only
```

**Division of responsibility**

| Agent | Reads | Writes | Can order |
| --- | --- | --- | --- |
| Scout | quotes, bars, news | one JSON Lines proposal per ticker | **never** — no Bash/Write/Edit, read-only prompt |
| Guard | Scout's proposal, broker state, control.json | decisions.jsonl, tickets.json, equity.json, orders | yes — the only path to the broker, and only when unlocked |
| Coordinator | nothing of its own | Slack | **never** — zero tools |

**The loop, every 15 minutes (10:00–15:00 ET):** Coordinator → Scout → *cost gate* → Guard → Slack. Scout also reports open positions in acc 5829927, so the coordinator skips Guard when there is no BUY and no open position, relaying Scout's lines and one `QUIET CYCLE` record instead. Any BUY, any open position or an unreadable position count calls Guard. Guard rebuilds its state from the broker on every cycle (`orders today`, `entries per ticker`, `day P&L`, `peak equity`, positions, open orders) and never carries a number forward from the previous cycle.

## Trading lock

Guard reads `control.json` at the start of every cycle. Missing, unreadable or invalid counts as `kill = true`.

| State | `control.json` | Guard behaviour |
| --- | --- | --- |
| **Current** | none bound (`files: {}`) | every cycle is kill = true: verdicts and tickets only, **no orders** |
| Unlocked | `{"stage": 1, "kill": false}` bound | tickets only; each order needs a human `APPROVE <ticket_id>` |
| Killed | `{"stage": 1, "kill": true}` bound | no new orders, stops and targets stay |

Current status is mirrored on the dashboard banner and in `dashboard/data/lock.status.json`. Unlock and re-lock steps: [`control/README.md`](control/README.md).

## Repo layout

```
agents/            template configs (secrets redacted) + the stored system prompt of each agent
control/           control.locked.json, control.unlocked.json, unlock procedure
dashboard/         local read-only dashboard (one command)
docs/PRD.md        product requirements
tests/             the exact dry-run prompts and the 2026-11-18 results
logs/              decisions.jsonl — one line per decision, rejections included
skills/            mag7-orb-scan, packaged in QCA skill format (not uploaded)
AGENTS.md          the versioned handbook: every prompt change, timestamped
CHANGELOG.md
```

## Setup

Requirements: Node.js 22+ (uses the built-in `fetch`), a Qoder account, and access to the moomoo Vault used by the templates.

```bash
cd codebase
cp .env.example .env      # then put your PAT in it: PAT=<your token>
```

`.env` is git-ignored and has never been committed. The dashboard reads the PAT **server-side only**; it is never sent to the browser and never logged.

## Run the dashboard

```bash
cd codebase/dashboard
npm run dev
# dashboard: http://localhost:5173
```

No dependencies to install — it is a dependency-free Node HTTP server plus three static files.

| Panel | Source | Today |
| --- | --- | --- |
| Trading locked / unlocked banner | `dashboard/data/lock.status.json` | LOCKED, from the Guard fail-closed state |
| Equity, cash, day P&L, positions, open orders | `dashboard/data/account.snapshot.json` | real values from a read-only Guard read, **static** — the server cannot reach the Moomoo MCP (account tools fail with `MCP error -32603` outside an agent session) |
| Equity curve | `dashboard/data/equity.samples.json` | **not connected** — one sample is not a curve |
| Rejections by rule R1–R13 | `logs/decisions.jsonl` | live |
| Decision log | `logs/decisions.jsonl` | live |
| Agents & cycles | Qoder Cloud API with the server-side PAT | **not connected** — HTTP 401 from `api.qoder.com/api/v1/cloud/sessions` |

Every panel that has no live source says **NOT CONNECTED** and why; nothing is filled in with invented numbers. Add `?demo=1` to the URL to preview the layout with fixtures, each panel badged **DEMO**.

## Unlock paper trading

Guard refuses orders today. The sequence, in full, is in [`control/README.md`](control/README.md):

1. Upload `control/control.unlocked.json` to QCA Files **renamed `control.json`**.
2. Bind it to Guard: `files = {"file_<id>": {"enabled": true}}` via `update_forward_template`.
3. Re-read Guard and confirm `files` is the new binding and nothing else moved.
4. Run one Guard cycle and confirm it prints `stage 1`, `kill false`, and one equity sample.
5. Only then does a Stage 1 ticket become executable, and only on an exact `APPROVE <ticket_id>`.

To re-lock: bind the locked file instead, or set `files` back to `{}`.

## Evidence

- `AGENTS.md` — every prompt change with a timestamp, a before/after table, and the stored prompt text.
- `logs/decisions.jsonl` — the decision log, dry-run entries marked `"dry_run": true`.
- `tests/results-2026-11-18.md` — T1, S2, T2–T7 results with the evidence for each, plus the findings (F1–F4).
- `dashboard/` — the same data, read-only.

## Safety properties worth checking in the code

- Guard's account check is hard-coded to `5829927` / "Moomoo x Qoder AI Paper Trading Agent Challenge" / `market_id 100`, with an explicit ban on the margin paper account `5838840`.
- Guard never resizes a proposal: a mis-sized order is rejected (R6), not corrected.
- Guard cannot act on coordinator text (R13) and needs the exact string `APPROVE <ticket_id>` inside a 5-minute window.
- Scout has no write tool of any kind.
