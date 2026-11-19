# Coordinator v9 — APPLIED 2026-11-20 01:56:46 +08:00

The live Coordinator is v9 (`updated_at 2026-11-20T01:56:46+08:00`, archive
`agents/coordinator/system-prompt.md`). This file records what v9 changed and why. The earlier draft
that enumerated `"BUY"` or `"SHORT"` was not applied: it would have reproduced the same bug the moment
Phase B introduced a call or put action.

## Why

v8's cost gate counted entries as `buys` = lines whose `"side"` is `"BUY"`. Scout v11 emits
`side: "BUY" | "SHORT" | "HOLD"`, so a SHORT scored zero. A cycle with one short, no long and no open
position satisfied "quiet cycle" and Guard was never called: the short was silently dropped at the gate.
Enumerating the action names would have left the identical gap for Phase B's `CALL` and `PUT`.

## What changed

### 1. Cost gate step 1 — test "not HOLD", never a list

```text
1. `entries` = the number of lines whose `"side"` is anything other than `"HOLD"`. The test is "not
   HOLD", never a list of names: `"BUY"`, `"SHORT"`, a call or put action added later, and any token
   you do not recognise all count as an entry. A line whose `side` is missing, null or unreadable also
   counts as an entry. Never enumerate the actions you expect — this step must not need editing when a
   new action is introduced.
```

Steps 2–5 are unchanged: `open_positions` comes from any one line's `account_check`; a missing,
non-`ok` or non-numeric count is unknown and unknown calls Guard; otherwise it is a quiet cycle.

The failure direction is one-sided in the safe way. The only new outcome versus v8 is a cycle that
reaches Guard that previously would not have; nothing that reached Guard before is suppressed now.

### 2. Status-line key — `entries=` in place of `buys=`

```text
- Quiet cycle: `QUIET CYCLE | cycle_id=<cycle_id> | entries=0 | open_positions=0 | guard=not_called`
- Guard called: `STATUS | cycle_id=<cycle_id> | entries=<n> | open_positions=<n> | guard=called`
- Failure: `STATUS | cycle_id=unknown | entries=unknown | open_positions=unknown | guard=called`
```

"buys" is wrong for a CALL or PUT action. `dashboard/lib/parse.mjs` accepts both keys
(`(?:buys|entries)=`) and stores the value in `status.buys`, which `state.mjs` uses to mark a slot
active, so the history already in Slack and `logs/decisions.jsonl` still parses.

### 3. Quiet-cycle boundary — the definition is stated

```text
- A quiet cycle posts nothing. A quiet cycle is one where every proposal line has `"side": "HOLD"` and
  no position is open and Guard was not called. Then your reply is the single `QUIET CYCLE` status
  line: no order, no fill, no exit, no error. Silence is the correct quiet-cycle outcome.
```

## Verification

Re-read after the push: `created_at` / `updated_at` `2026-11-20T01:56:46+08:00`, `status: active`, only
`system` differs. `tools` still `agent_toolset_20260401` with `enabled_tools: []` and every built-in
disallowed; `vaults` still `vault_00vuyztkv9hj44n7lmf7`; `mcp_servers` still the moomoo declaration
with no `mcp_toolset`; `multiagent` still children Scout and Guard; `files: {}`; model
`qfmodel`/medium/200k; no environment variables. The push re-sent the identical tool list and the
`multiagent` object because `tools[]` is replaced wholesale on update.

## What the gate does now, by cycle shape

| Situation | Guard |
| --- | --- |
| Any line with a side other than `HOLD` (BUY, SHORT, CALL, PUT, an unknown token) | called |
| Every line `HOLD`, but ≥1 open position | called — stops and targets are swept every cycle |
| Every line `HOLD`, flat, `account_check` readable | not called; one `QUIET CYCLE` line |
| `account_check` missing, not `ok`, non-numeric, or the lines are not JSON | called — unknown is never zero |
| Flatten, daily report, pre-flight | called directly, Scout not consulted |

Phase B's option actions therefore reach Guard with no further Coordinator edit.
