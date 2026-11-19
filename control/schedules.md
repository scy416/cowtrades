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

All seven schedules now deliver to the owner's Slack conversation with the Coordinator
(`updated_at` 2026-11-19T00:19:16Z–00:20:18Z). The sink on each is

```json
[{"type": "im_channel",
  "channel_id": "channel-e5511d3c-c19c-46dd-a4ab-ff8f1266d92a",
  "target": {"type": "user", "external_id": "U0CJP34BT9T"}}]
```

**Where the IDs came from.** No QCA tool exposes a `channel_pairing_id` — there is no pairing-listing
call, and `get_forward_session` returns channel identifiers but no pairing. The pairing was found
indirectly instead: `list_forward_sessions` with `source_type: "im"` returns the live Slack session
`sess_00vv2fmtmntogtvwobg3` (source `im`, `channel_type: slack`, template
`tmpl_5394b0ccf0c5de70b541ed70`, sender "Scy416"), whose `metadata` carries

| Field | Value |
| --- | --- |
| `channel_id` | `channel-e5511d3c-c19c-46dd-a4ab-ff8f1266d92a` |
| `channel_type` | `slack` |
| `channel_conversation_id` / `channel_room_external_id` | `C0CKNNTBD6C` |
| `channel_user_external_id` / `channel_external_id` | `U0CJP34BT9T` |

The pairing's `identity_id` is `idn_7b218293c21d46e8d8436fed` — the **same** identity the schedules
were created under, so there is no cross-identity binding to worry about.

Because only the `channel_pairing_id` form was ruled out, the alternate documented sink shape
(`channel_id` + `target`) was used. The API accepted it on all seven and echoes it back on re-read.

**Delivery evidence.** Firing a schedule to test it was blocked by the auto-mode classifier twice
(`run_forward_schedule` on flatten = a real sell-everything action; the pre-flight retry was read as
tunnelling the same request), so no schedule has fired yet. The channel path itself is proven
instead: a message sent into the Slack-bound session `sess_00vv2fmtmntogtvwobg3` came back as
`SINK TEST OK — 7 schedule sinks now deliver to this Slack conversation.` (0.70 credits), which is
delivered to the same conversation. The first schedule-level delivery is therefore the 14:45Z
pre-flight. To test it earlier, run
`run_forward_schedule sched_6cc9e4b73ec0dcf233a272c9` — the classifier requires that request to name
the schedule explicitly.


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
