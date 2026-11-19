# Schedules — created 2026-11-19 00:03–00:05 UTC

Status: **all seven exist on the platform and are `active`.** Read back from
`list_forward_schedules` at 2026-11-19T00:12Z; the response below is the record of truth.
`last_run_at` is `null` on every one — nothing has fired yet.

Template: Coordinator `tmpl_5394b0ccf0c5de70b541ed70`, environment `env_00vvjrnc0mtq9didfiwt`,
identity `idn_7b218293c21d46e8d8436fed`. Timezone `America/New_York` (ET, EST, UTC−5 in November;
SGT = ET + 13h). Every schedule delivers to the owner's Slack conversation — see "Slack" below.

Common to all seven: `session_mode: new_session`, `max_concurrent_runs: 1`, `timeout_ms: 900000`,
`source: api`, `metadata.competition_account: 5829927`.

## The seven

| # | Name | ID | Trigger | Fires from → to |
| --- | --- | --- | --- | --- |
| 1 | `mag7-flatten-2026-11-19-to-25` | `sched_31033bc093b8b3b53cf2a2c2` | cron `45 15 * * 1-5` | `2026-11-19T05:00Z` → `2026-11-26T04:59Z` |
| 2 | `mag7-flatten-2026-11-27-halfday` | `sched_ebba7728a6a7f64eaa2c3b67` | once `2026-11-27T17:45Z` | — |
| 3 | `mag7-daily-report-2026-11-19-to-25` | `sched_6293200bcc3150fb86978390` | cron `10 16 * * 1-5` | `2026-11-19T05:00Z` → `2026-11-26T04:59Z` |
| 4 | `mag7-daily-report-2026-11-27-halfday` | `sched_7e602c60283d0d05f84f3faf` | once `2026-11-27T18:10Z` | — |
| 5 | `mag7-preflight-2026-11-19` | `sched_6cc9e4b73ec0dcf233a272c9` | once `2026-11-19T14:45Z` | — |
| 6 | `mag7-cycle-A-2026-11-19-to-25` | `sched_bd9addca040f0c9f79e3cc1e` | cron `*/15 10-14 * * 1-5` | `2026-11-19T15:00Z` → `2026-11-25T20:00Z` |
| 7 | `mag7-cycle-B-2026-11-27-halfday` | `sched_d7e813d03d9a2ad63a28388e` | cron `*/15 10-11 * * 5` | `2026-11-27T15:00Z` → `2026-11-27T17:00Z` |

`max_attempts`: **1** on both trading cycles and on the pre-flight (a retry would re-evaluate stale
data, and the pre-flight's message tells you what to fix); **2** on flatten and daily report (9 and 3).

`initial_events`: the single words `flatten`, `daily report`, `pre-flight`, `cycle`. Guard's prompt
switches on them; the Coordinator passes them through.

## Fire dates, all of them

| Schedule | ET dates and times | Fires |
| --- | --- | --- |
| 1 flatten | Nov 19, 20, 23, 24, 25 at 15:45 | 5 |
| 2 flatten half-day | Nov 27 at 12:45 | 1 |
| 3 daily report | Nov 19, 20, 23, 24, 25 at 16:10 | 5 |
| 4 report half-day | Nov 27 at 13:10 | 1 |
| 5 pre-flight | Nov 19 at 09:45 | 1 |
| 6 cycle A | Nov 19, 20, 23, 24, 25 at 10:00, 10:15 … 14:45 | 20 × 5 = 100 |
| 7 cycle B | Nov 27 at 10:00, 10:15, 10:30, 10:45, 11:00, 11:15, 11:30, 11:45 | 8 |

Total **121** fires.

**Nov 26 (Thanksgiving) fires nothing.** It is inside cron day `1-5` for schedules 1, 3 and 6, but
1 and 3 stop at `2026-11-26T04:59Z` (Nov 25 23:59 ET) and 6 stops at `2026-11-25T20:00Z` (Nov 25
15:00 ET). Schedule 6's last fire is therefore Nov 25 14:45 ET — inside the entry window, not after it.

**No weekends.** `1-5` on 1, 3, 6; `5` on 7. Schedule 7 is pinned to Friday *and* stopped at
`2026-11-27T17:00Z`, so it cannot fire on any other Friday.

**Nov 27 is the half day.** Entries 10:00–12:00 ET (schedule 7), flatten 12:45 ET (schedule 2),
report 13:10 ET (schedule 4). Nothing else runs that day; cycle A has already stopped on Nov 25.

## Next fire of each kind (as of 2026-11-19T00:12Z)

| Schedule | Next fire (UTC) | ET | SGT |
| --- | --- | --- | --- |
| 5 pre-flight | `2026-11-19T14:45:00Z` | Nov 19 09:45 | Nov 19 22:45 |
| 6 cycle A (first) | `2026-11-19T15:00:00Z` | Nov 19 10:00 | Nov 19 23:00 |
| 1 flatten | `2026-11-19T20:45:00Z` | Nov 19 15:45 | Nov 20 04:45 |
| 3 daily report | `2026-11-19T21:10:00Z` | Nov 19 16:10 | Nov 20 05:10 |
| 7 cycle B | `2026-11-27T15:00:00Z` | Nov 27 10:00 | Nov 27 23:00 |
| 2 flatten half-day | `2026-11-27T17:45:00Z` | Nov 27 12:45 | Nov 28 01:45 |
| 4 report half-day | `2026-11-27T18:10:00Z` | Nov 27 13:10 | Nov 28 02:10 |

## Slack

All seven schedules deliver to the **channel conversation `C0CKNNTBD6C`**, set at 00:25:10Z–00:25:37Z:

```json
[{"type": "im_channel",
  "channel_id": "channel-e5511d3c-c19c-46dd-a4ab-ff8f1266d92a",
  "target": {"type": "group", "external_id": "C0CKNNTBD6C"}}]
```

**Two shapes were tried.** A first pass at 00:19–00:20Z targeted the user
(`{"type": "user", "external_id": "U0CJP34BT9T"}`) and nothing arrived in Slack — that form is
persisted but does not deliver to this channel. The `group` form targeting the conversation id does.

`channel_conversation_id` is **not** accepted in the sink object: adding it returns HTTP 400. The
conversation id belongs in `target.external_id` only.

### Where the ids came from

No QCA call exposes a `channel_pairing_id`, so the pairing was located through the live Slack session
`sess_00vv2fmtmntogtvwobg3` (`list_forward_sessions` with `source_type: "im"`, template Coordinator,
sender "Scy416"). Its `metadata` gave `channel_id` `channel-e5511d3c-c19c-46dd-a4ab-ff8f1266d92a`,
`channel_type` `slack`, conversation `C0CKNNTBD6C`, user `U0CJP34BT9T`. Its `identity_id` is
`idn_7b218293c21d46e8d8436fed` — the **same** identity the schedules were created under, so there was
never a cross-identity binding to solve.

### Delivery — proven

The pre-flight schedule was run manually at 00:25:41Z as the delivery test (authorised by the owner):

| Field | Value |
| --- | --- |
| run | `srun_68d21324076b08dd294d8039` |
| session | `sess_00vx11vv4rtvkrnfqmdw` |
| status | `completed`, 78.6 s |
| `push_sink` | `im_channel` |
| `push_status` | **`succeeded`** at 00:27:00Z |
| payload | `.PRE-FLIGHT OK. CONTROL={stage:2, kill:false}. Market clock 2026-11-18 16:00 ET … Open positions: 0. Open orders: 0. … No orders placed.` + `STATUS \| run=preflight \| guard=called` |

Two things to know about the payload: it begins with `.` (the Coordinator's waiting-turn placeholder,
posted as its own message) and it ends with the status line. The manual run did **not** consume the
one-off trigger — `upcoming_runs_at` still lists `2026-11-19T14:45:00Z`.

### If a run ever fails to arrive

The Slack-side alternative is to create the schedules **from the channel**, where delivery is implicit.
Archive the API-created ones after the channel ones are confirmed, so nothing fires twice:

`archive_forward_schedule` on all seven ids, then `list_forward_schedules` should return only the
channel-created set.



## Differences from the earlier draft

| Item | Draft | Created |
| --- | --- | --- |
| Cycle A `stop_at` | `2026-11-25T23:59-05:00` | `2026-11-25T20:00Z` (15:00 ET) — belts and braces against a late Nov 25 fill |
| Cycle `max_attempts` | 2 | **1** |
| Flatten / report `max_attempts` | 3 | 2, and 2 (no schedule uses 3) |
| `max_concurrent_runs` | "left out on purpose" | `1` on every schedule, including flatten |
| `metadata` | none | `competition_account: 5829927` plus a `purpose` string on each |

On `max_concurrent_runs: 1` the earlier note worried a flatten would queue behind a slow cycle. In
practice the cycles are capped at 15 minutes and the flatten runs at 15:45 ET, 45 minutes after the
last cycle starts; queueing costs a few minutes at worst, and never running two Guard sessions at
once is worth more.

## Stop everything

1. `pause_forward_schedule` on `sched_bd9addca040f0c9f79e3cc1e` (and cycle B if it is Nov 27).
2. Flatten: `run_forward_schedule` on `sched_31033bc093b8b3b53cf2a2c2`, or create one Coordinator
   session with the word `flatten`.
3. Broker stops are independent of every agent and stay in place regardless.
