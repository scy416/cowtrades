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

Create `codebase/.env` by hand and put these three variables in it, one per line as `KEY=value`:

| Variable | What it is for |
| --- | --- |
| `PAT` | Qoder Cloud Agents personal access token, used server-side for read-only `GET`s on `/api/v1/forward` |
| `SLACK_BOT_TOKEN` | Slack bot token (`xoxb-…`) for read-only `conversations.history` on the run channel |
| `SLACK_CHANNEL_ID` | the Slack conversation the runs post to (defaults to `C0CKNNTBD6C`) |

No example file is shipped and no value belongs in this repo. `.env` is git-ignored and has never been committed. The dashboard reads the PAT and the Slack token **server-side only**; neither is sent to the browser, printed, logged or written to disk by the process, and the health and state endpoints report a secret only as `set` or `missing`.

## Run the dashboard

Tonight, from the repo root:

```bash
cd codebase/dashboard && npm start
# open http://localhost:5173
```

One command, no dependencies to install (Node 22+, built-in `fetch`). It reads `codebase/.env` **server-side only**: the PAT and the Slack token never reach the browser, are never logged, and are never written anywhere by the process. Leave it running; the page refreshes itself every 20 s and the server re-polls both sources every 60 s.

### Where the data comes from

| Source | Call | Used for |
| --- | --- | --- |
| **QCA** (primary) | `GET https://api.qoder.com/api/v1/forward/sessions?template_id=<coordinator>` then `GET /sessions/<id>/events` | the Coordinator's final message and Guard's raw thread message, plus session metadata and credits |
| **Slack** (second) | `conversations.history` on `C0CKNNTBD6C` | the same text as it was delivered, used when QCA is down or a session is missing |

The header shows each source's state (`QCA ok/down`, `Slack ok/down`) and which source the panels are reading (`live source qca`, `slack`, or `qca+slack` when both carried the same run). A run that appears in both is de-duplicated by its text and `cycle_id`, not double-counted.

### What each panel shows

| Panel | Reads | Notes |
| --- | --- | --- |
| Pre-flight | `PRE-FLIGHT OK` / `PRE-FLIGHT FAILED: …` | one-off 2026-11-19 09:45 ET; shows `N/A` after that day |
| Day P&L & equity | `R9 TRIGGERED day_pnl …`, or `day P&L $…` / `equity $…` in Guard's prose | states which line it used |
| Runs & orders | `QUIET CYCLE` / `STATUS` lines | runs, quiet cycles, buys, orders, fills, exits |
| Cycle timeline | the schedule table mirrored in `dashboard/lib/schedules.mjs` | one 15-minute slot per expected fire: **quiet**, **buy**, **error**, **pending**, or **missed** when no message arrived 10 minutes after a fire |
| Round trips | broker fills, joined per position | one row per closed position: entry fill, closing fill and the reason; P&L is the price difference × quantity, before fees; the day total is the sum |
| Open now | broker positions with no closing fill | the entry, the latest reported stop and the resting target; a position that is still open has no Exit |
| Orders & fills (detail) | `ORDER`, `FILL`, `EXIT` lines, broker restatements | collapsed by default. One row per order ID with WORKING / FILLED / CANCELLED / REPLACED, and one row per fill; a daily report can confirm a fill but never creates one |
| Rejections by rule | `REJECT <ref> <ticker> <rule> <reason>` | counts per R1–R13, plus the last five lines |
| Errors | `ERROR`, `NO-STOP`, `R9`, `R10`, `guard=error`, failed pre-flight | |
| Skipped runs | expected slots with no message | what "MISSED" means |
| Flatten & daily report | `STATUS \| run=flatten` / `run=daily_report` plus their text | |
| **Test** tab | everything dated before 2026-11-19 22:45 SGT | dry runs and sink tests; never counted as live |

The header's **STALE** badge appears when the market is open (10:00–15:45 ET, 12:45 on Nov 27) and no new run has arrived for over 20 minutes.

Every poll appends what it parsed to `logs/decisions.jsonl`, de-duplicated by content key, `cycle_id`, ticket and order id — so the repo keeps the evidence even if Slack scrolls away. The format is the dashboard's own (`dk`, `slot`, `kind`, `status`, `notify[]`), separate from the `dry_run` lines already in that file.

Tests for the parser, the state builder and the log writer:

```bash
cd codebase/dashboard && npm test
```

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
