# Schedules — drafts only (nothing created)

Status: **none of these exist on the platform.** No `create_forward_schedule` call has been made.
The Coordinator template carries `schedule_creation_enabled: false` and no schedule tool in its
`tools[]`, so no agent can create, edit or delete a schedule either. The human creates these in the
console, or by an explicit request naming each one.

Template: Coordinator `tmpl_5394b0ccf0c5de70b541ed70`, environment `env_00vvjrnc0mtq9didfiwt`,
identity `idn_7b218293c21d46e8d8436fed`. All times are `America/New_York` (ET, EST in November).

## What changed from the earlier draft

| Schedule | Before | Now |
| --- | --- | --- |
| Trading cycle | to 15:30 ET | **10:00–14:45 ET**, last cycle 14:45 so a 15-minute entry can still fill before the 15:00 cutoff |

Everything else is unchanged: flatten 15:45 ET (12:45 ET on Nov 27), daily report 16:10 ET.

## 1. Trading cycle, Nov 19–25

```json
{
  "name": "mag7-cycle-2026-11-19..25",
  "template_id": "tmpl_5394b0ccf0c5de70b541ed70",
  "environment_id": "env_00vvjrnc0mtq9didfiwt",
  "identity_id": "idn_7b218293c21d46e8d8436fed",
  "description": "Mag 7 breakout cycle every 15 minutes. Entries 10:00-15:00 ET; the last cycle starts 14:45.",
  "initial_events": [{"type": "user.message", "content": "Trading cycle. Run one cycle."}],
  "trigger_policy": {
    "type": "cron",
    "expression": "*/15 10-14 * * 1-5",
    "timezone": "America/New_York",
    "start_at": "2026-11-19T00:00:00-05:00",
    "stop_at": "2026-11-25T23:59:00-05:00"
  },
  "execution": {"max_attempts": 2, "timeout_ms": 900000},
  "sinks": []
}
```

Fires 10:00, 10:15 … 14:45 ET (21 runs a weekday). `stop_at` keeps it off Thanksgiving.

## 2. Trading cycle, Nov 27 (half day)

```json
{
  "name": "mag7-cycle-2026-11-27-halfday",
  "template_id": "tmpl_5394b0ccf0c5de70b541ed70",
  "environment_id": "env_00vvjrnc0mtq9didfiwt",
  "identity_id": "idn_7b218293c21d46e8d8436fed",
  "description": "Half-day cycle. Entries 10:00-12:00 ET; the last cycle starts 11:45.",
  "initial_events": [{"type": "user.message", "content": "Trading cycle. Run one cycle."}],
  "trigger_policy": {
    "type": "cron",
    "expression": "*/15 10-11 * * 5",
    "timezone": "America/New_York",
    "start_at": "2026-11-27T00:00:00-05:00",
    "stop_at": "2026-11-27T23:59:00-05:00"
  },
  "execution": {"max_attempts": 2, "timeout_ms": 900000},
  "sinks": []
}
```

Fires 10:00 … 11:45 ET (8 runs). The 12:00 window close is the scanner's own check.

## 3. Flatten, Nov 19–25

```json
{
  "name": "mag7-flatten-2026-11-19..25",
  "template_id": "tmpl_5394b0ccf0c5de70b541ed70",
  "environment_id": "env_00vvjrnc0mtq9didfiwt",
  "identity_id": "idn_7b218293c21d46e8d8436fed",
  "description": "Sell everything at market at 15:45 ET.",
  "initial_events": [{"type": "user.message", "content": "flatten"}],
  "trigger_policy": {
    "type": "cron",
    "expression": "45 15 * * 1-5",
    "timezone": "America/New_York",
    "start_at": "2026-11-19T00:00:00-05:00",
    "stop_at": "2026-11-25T23:59:00-05:00"
  },
  "execution": {"max_attempts": 3, "timeout_ms": 900000},
  "sinks": []
}
```

## 4. Flatten, Nov 27

```json
{
  "name": "mag7-flatten-2026-11-27-halfday",
  "template_id": "tmpl_5394b0ccf0c5de70b541ed70",
  "environment_id": "env_00vvjrnc0mtq9didfiwt",
  "identity_id": "idn_7b218293c21d46e8d8436fed",
  "description": "Half-day flatten: sell everything at market at 12:45 ET.",
  "initial_events": [{"type": "user.message", "content": "flatten"}],
  "trigger_policy": {
    "type": "once",
    "expression": "",
    "timezone": "America/New_York",
    "start_at": "2026-11-27T12:45:00-05:00"
  },
  "execution": {"max_attempts": 3, "timeout_ms": 900000},
  "sinks": []
}
```

## 5. Daily report, Nov 19–25

```json
{
  "name": "mag7-daily-report-2026-11-19..25",
  "template_id": "tmpl_5394b0ccf0c5de70b541ed70",
  "environment_id": "env_00vvjrnc0mtq9didfiwt",
  "identity_id": "idn_7b218293c21d46e8d8436fed",
  "description": "Daily report at 16:10 ET / 05:10 SGT.",
  "initial_events": [{"type": "user.message", "content": "daily report"}],
  "trigger_policy": {
    "type": "cron",
    "expression": "10 16 * * 1-5",
    "timezone": "America/New_York",
    "start_at": "2026-11-19T00:00:00-05:00",
    "stop_at": "2026-11-25T23:59:00-05:00"
  },
  "execution": {"max_attempts": 2, "timeout_ms": 900000},
  "sinks": []
}
```

## 6. Daily report, Nov 27

```json
{
  "name": "mag7-daily-report-2026-11-27-halfday",
  "template_id": "tmpl_5394b0ccf0c5de70b541ed70",
  "environment_id": "env_00vvjrnc0mtq9didfiwt",
  "identity_id": "idn_7b218293c21d46e8d8436fed",
  "description": "Half-day report at 16:10 ET / 05:10 SGT.",
  "initial_events": [{"type": "user.message", "content": "daily report"}],
  "trigger_policy": {
    "type": "once",
    "expression": "",
    "timezone": "America/New_York",
    "start_at": "2026-11-27T16:10:00-05:00"
  },
  "execution": {"max_attempts": 2, "timeout_ms": 900000},
  "sinks": []
}
```

## Open items before any of these is created

1. **Slack sink.** `sinks: []` in every draft. Until a Slack channel is connected, the Coordinator
   has no delivery surface: its reply exists only in the session. Fill `sinks` from the connected
   channel before enabling the cycle schedules.
2. **`once` trigger still carries an empty `expression`.** The schema allows it; confirm in the
   console that a `once` schedule accepts the key rather than omitting it.
3. **`execution.timeout_ms`** is a draft value (15 minutes) matched to the cycle interval. A longer
   run would overlap the next cycle.
4. **Guard overlap.** A cycle run and a flatten run can overlap if a cycle takes longer than 15
   minutes. `max_concurrent_runs: 1` was left out on purpose: it would queue the flatten behind a
   slow cycle, which is the wrong order for a time stop.
