# Vtilities

Vtilities provides a standalone Rust CLI and PowerShell 7 tools for Windows and Linux.
Check or update Claude Code and Codex across machines, run GitHub commands as a bot, create ZIP files and convert videos with FFmpeg.

## Start here

For client commands, [download or build the CLI](Docs/Vtilities%20-%20Installation.md#standalone-ai-cli).
Put the executable on PATH and run it from any shell. The other tools use PowerShell in the repository root.

```text
vtilities-ai versions
vtilities-ai update --dry-run
vtilities-ai update --tool codex
```

The default target is the local machine. Updates use the native clients that you already installed.
See [Installation](Docs/Vtilities%20-%20Installation.md) to add WSL or SSH targets.
For .NET libraries, see [NuGet releases](Docs/Vtilities%20-%20NuGet.md) to validate packages and resume a partial upload.

## Commands

| Command | Purpose |
| --- | --- |
| `vtilities-ai versions` | Read client versions without an update. |
| `vtilities-ai update` | Update installed clients and read their versions again. |
| `vtilities-ai update --tool claude` | Update only Claude Code. |
| `vtilities-ai install codex` | Install a missing Codex client on a Linux target. |
| `./Import-Vtilities.ps1` | Load the file, archive and video commands. |
| `./Remove-Vtilities.ps1` | Unload the module from this session. |
| `./Install-GitHubBot.ps1` | Install the [GitHub bot launcher](Docs/Vtilities%20-%20GitHub%20Bot.md) outside the checkout. |
| `./Invoke-GitHubBot.ps1 gh whoami` | Check the GitHub App identity for this host. |

## Files and video

For [video commands](Docs/Vtilities%20-%20Installation.md#video), put FFmpeg on PATH.

```powershell
./Import-Vtilities.ps1
Compress-ArchiveSafe -EnableLogging $false -SourcePath ./Logs -TargetFileName ./Logs.zip
Compress-Video ./clip.mp4 short.mp4 -UseCpu -UseH264
Convert-VideoFolder ./Clips -Resolution 1280:720 -UseCpu -UseH264
```

Choose a new output file. The commands keep the input and refuse to replace an existing output.
The default video encoder uses NVIDIA hardware.
Use `-UseCpu` for software encoding. `Convert-Videos` is an alias for `Convert-VideoFolder`.

## More information

- [Client updates](Docs/Vtilities%20-%20Client%20Updates.md) covers progress, failures and retries.
- [Testing](Docs/Vtilities%20-%20Testing.md) lists the local commands and CI checks.
- [License](LICENSE) covers use and distribution.
