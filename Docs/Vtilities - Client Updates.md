# Client updates

[Install the standalone CLI](Vtilities%20-%20Installation.md#standalone-ai-cli) on the machine that starts the work.
The default target is local. Remote work requires an explicit selection.

```text
vtilities-ai versions
vtilities-ai versions --all --json
vtilities-ai update --target PC,Server --tool codex --dry-run
vtilities-ai update --target PC,Server --tool codex
vtilities-ai install codex --target Server --yes
```

## Plan a run

- Select targets by name or alias with `--target`. Repeat it or separate names with commas. Use `--all` for all targets.
- Use `--config FILE` for a [target list](Vtilities%20-%20Installation.md#add-targets). The CLI validates the entire file before it starts a client.
- `versions` and `update` select Claude Code and Codex by default. Choose one with `--tool claude` or `--tool codex`.
- `update` only updates installed clients. `install codex` installs a missing client on Linux, WSL or SSH.
- `--dry-run` reads versions without writes. Otherwise the CLI asks once for the selected plan.
  Use `--yes` for unattended writes or writes with `--json`.
- Set `--jobs` from 1 to 32. The default is four concurrent targets. Use 1 for sequential work.
  Each operation has its own `--timeout` in seconds from 1 to 3600. The default is 600.

## Execution

```mermaid
flowchart TD
    Plan[Validate targets and confirm writes] --> Pool[Run targets in parallel]
    Pool --> Read[Read the installed version]
    Read --> Change{Change needed and approved?}
    Change -->|No| Report[Report the result]
    Change -->|Yes| Update[Run one update or install]
    Update -->|Success or lost reply| Verify[Read the installed version]
    Verify -->|Confirmed| Report
    Verify -->|Uncertain| Unknown[Report Unverified]
    Update -->|Client error| Failure[Report Failed]
```

Each target runs one client at a time. Both clients normally share a Bash session on Linux, WSL or SSH.
The Bash session holds a lock across writes. Windows uses a per-user file lock under `%LOCALAPPDATA%/Vtilities`.
A detached helper can continue after the native client exits and closes both output streams.

Only client output can supply a version or signal a missing client. The CLI keeps the reported version across later warnings.
It rejects text lines over 64 KiB. Bash drops NUL bytes before it forwards text.
A lost reply or oversized update record triggers a version read. Only SSH reads can retry.
If an update times out and the version check fails, the result includes both reasons.
The CLI never repeats an update or installation.

## Cancel a run

Press Ctrl+C to stop new work and close active sessions. Linux also handles SIGTERM and SIGHUP.
If the parent ignores SIGHUP, as with `nohup`, the CLI keeps that setting.
Completed results remain visible. Unstarted work and interrupted reads show `Cancelled`.
A write interrupted before verification shows `Unverified` with an empty final version.
A remote installer can stop partway or outlive a closed connection. Run `vtilities-ai versions --target Server` before another update.

## Results

The table shows one row per target, one column per client and one progress bar.
A question mark means the version is unknown. Use `--plain` to disable live output or set `NO_COLOR` to disable color.
Use `--verbose` for diagnostic output. Review logs before sharing them.

`--json` disables the live table and writes one array to stdout in configuration order. Diagnostics go to stderr.
If the caller stops reading stderr, the CLI can drop diagnostic lines to finish the run.
Each entry contains `target`, `tool`, `before`, `version`, `status` and `message`. An unavailable version is an empty string.

| Exit | Meaning |
| --- | --- |
| 0 | All results are OK, Updated, Installed, Unchanged or Skipped. |
| 1 | At least one client is Missing or Failed, or the CLI cannot write the results. |
| 2 | Invalid arguments, invalid configuration or missing approval for an unattended write. |
| 3 | At least one write is Unverified. Check the version before any new write. |
| 130 | The user declined the plan or interrupted the run. Inspect individual results for Unverified writes. |

Cancellation takes precedence over other results. An uncertain write takes precedence over an ordinary failure.
