# control/ — the trading lock

Guard reads `control.json` at the start of every cycle and treats anything that is not exactly
`{"stage": 1|2|3, "kill": false}` as **kill = true**. A missing file counts as kill = true.

| File | Contents | Meaning |
| --- | --- | --- |
| `control.locked.json` | `{"stage": 1, "kill": true}` | Orders refused. Safe default. |
| `control.unlocked.json` | `{"stage": 1, "kill": false}` | Stage 1: tickets can be approved. Only after a human says so. |

## Current state (2026-11-18 23:25 SGT)

Guard `tmpl_08f3a72ad0dc301b9a8760b7` has **no file bound** (`files: {}`). `control.json` is absent
inside the sandbox, so Guard reads "missing" and refuses every order under R12. Trading is locked.

Neither file is uploaded. Uploading is the human's action — see below.

## To unlock later (do this only when you mean it)

1. In the Qoder Cloud Agents console, open **Files** and upload `control/control.unlocked.json`.
   The uploaded file must be named **`control.json`** — Guard reads that exact name.
2. Copy the File ID it returns (`file_...`).
3. Attach it to Guard `tmpl_08f3a72ad0dc301b9a8760b7` with:
   ```json
   {"files": {"file_<id>": {"enabled": true}}}
   ```
   The QCA MCP tool is `update_forward_template`; nothing else on the template changes.
4. Re-read the template (`get_forward_template`) and confirm `files` shows the binding and that
   `system`, `tools`, `vaults` and `mcp_servers` are untouched.
5. Open a Guard session and ask it to `Read control.json` and print `stage` and `kill`.
   Expect `stage: 1`, `kill: false`. If it reports missing or invalid, it will refuse orders —
   that is fail-closed, not a bug.

## To lock again

Bind `control.locked.json` the same way, or unbind everything (`{"files": {}}`). Unbinding is the
fastest lock: no file means kill = true.

## Rules that do not move

- Guard never writes, edits or deletes `control.json`. Only a human changes it.
- `stage` only ever moves 1 → 2 → 3 by a human edit. Any limit change returns to Stage 1.
- Env vars `KILL` / `STAGE` on the template are a record only. Guard must not read them.
