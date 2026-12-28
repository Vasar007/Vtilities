# Client updates

## Select a scope

Run these examples in PowerShell after you [set up the targets](Vtilities%20-%20Installation.md).

```powershell
./ai-update.ps1 -Target PC,Server -WhatIf
./ai-update.ps1 -Target PC,Server -Confirm
./ai-version.ps1 -PassThru | Where-Object Status -ne OK
./ai-update.ps1 -Tool codex -Target Server -InstallMissingCodex
```

`-WhatIf` reads versions and skips changes. `-Confirm` asks once per target.
If Codex is absent on Linux, `-InstallMissingCodex` allows the official installer to run.

## Execution

```mermaid
flowchart TD
    Start[Select targets] --> Local[Local job]
    Start --> Linux[WSL job]
    Start --> Remote[One job per SSH host]
    Local --> Read[Read each client version]
    Linux --> Read
    Remote --> Read
    Read --> Change{Update requested?}
    Change -->|No| Report[Report the result]
    Change -->|Yes| Update[Run the installer once]
    Update -->|Success or lost reply| Verify[Read the installed version]
    Verify -->|Confirmed| Report
    Verify -->|No reply| Retry[Retry the read on SSH]
    Retry --> Report
```

PowerShell selects the targets, asks for approval and displays the results.
Each job starts the [Rust worker](Vtilities%20-%20Installation.md#build-the-client-worker) for one target.
The worker owns the client processes and their timeouts. It sends each result to PowerShell as a line of JSON.
The default limit is four concurrent jobs. Set `-ThrottleLimit` to change it or use `-Sequential`.
Each job runs one client at a time. In a normal run, both clients share one SSH or WSL session per target.
`-TimeoutSeconds` limits each client operation. The default is 600 seconds.
Windows uses a local mutex to block a second writer. The Bash session holds a file lock across both clients.
If the reply to an update or installation is lost, the worker only reads the version again.
It reports `Unverified` if it cannot confirm the change. It never repeats the write.
The worker rejects a text line over 64 KiB to bound memory use.
For Bash sessions, this limit applies to the forwarded text. Bash drops NUL bytes before it sends the line.
During an update, a line over the limit triggers a version check and an `Unverified` result.
If you stop an installer, read the installed version before you try again.

## Read the table

The table shows one row per machine and one column per selected client.
During an update the arrow points to the version that the installer reports. A question mark means the target version is unknown.
The bar estimates progress from the stages of each operation. Once all jobs finish, it reaches 100%. This includes failed jobs.

| Result | Meaning |
| --- | --- |
| OK | The command read the version. |
| Updated or Installed | The command confirmed a different version or a new installation. |
| Unchanged | The installed version stayed the same. |
| Skipped | The command had no approval to make a change. |
| Missing | The selected client is absent. |
| Unverified | The update ran or the connection closed. The final state is uncertain. |
| Failed | A client or connection failed. |

For an uncertain result, run `./ai-version.ps1 -Target Server` before another update.
The toolkit never restarts a session. Restart an open client to use its new version.
Use `-Plain` for plain text and `-Verbose` for diagnostic output. Review logs before you share them.
`-PassThru` returns objects with Target, Tool, Before, Version, Status and Message.
The exit code is 1 for a missing client, a failure or an uncertain result. Otherwise it is 0.
