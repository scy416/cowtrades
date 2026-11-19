# Coordinator v9 — draft, NOT APPLIED

The live Coordinator is v8 (`updated_at 2026-11-19T08:17:19+08:00`, archive
`agents/coordinator/system-prompt.md`). This file records the three edits v9 needs and why the push
was refused. Nothing here is live; the consequence of leaving v8 in place is described at the bottom.

## Why

v8's cost gate counts entries as `buys` = lines whose `"side"` is `"BUY"`. Scout v11 emits
`side: "BUY" | "SHORT" | "HOLD"`, so a SHORT is counted as zero buys. A cycle with one short and no
long and no open position therefore satisfies "quiet cycle" and Guard is never called: the short is
silently dropped at the gate.

## The three edits

### 1. Cost gate step 1 (line 40)

```
1. `buys` = the number of lines whose `"side"` is "BUY".
```

becomes

```
1. `buys` = the number of lines whose `"side"` is "BUY" or "SHORT". An entry of either direction counts. A short is an entry and is never a quiet cycle.
```

The status-line key stays `buys=` so `dashboard/lib/parse.mjs` and the timeline need no change; its
meaning is now "entry proposals of either side".

### 2. Quiet-cycle sentence (line 12)

```
- A quiet cycle posts nothing. When Scout reports no BUY and no open position and Guard was not called, ...
```

becomes

```
- A quiet cycle posts nothing. When Scout reports no BUY, no SHORT and no open position and Guard was not called, ...
```

### 3. Stage 2 note (line 51)

Append one sentence so the relay does not describe a short as a rejection:

```
- A `SHORT` is an entry, not a rejection. Relay it exactly as Guard returns it; do not soften it to a HOLD.
```

## Refusal on record

The push was rejected:

> [Self-Modification] … The user's Phase A instructions name updating Scout/Guard/PRD but never mention
> modifying the Coordinator template or changing the stage/kill control state; this is scope escalation

Not retried. It clears when the owner names the Coordinator template update explicitly.

## While v8 stands

| Situation | What happens |
| --- | --- |
| Long proposal | Reaches Guard normally; Guard may place the order |
| Short-only cycle, no open positions | Reported `QUIET CYCLE | buys=0 | … | guard=not_called`; Guard never sees it; no order |
| Any open position | Guard is called regardless of side, so stops and targets are still swept every cycle |
| Flatten, daily report, pre-flight | Guard is called directly; unaffected |

Nothing unsafe happens in the short-only case — an order cannot be placed on a cycle Guard never
sees — but the short mirror is inert until this edit lands.
