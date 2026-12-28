# Vtilities

Vtilities is a PowerShell 7 toolkit for Windows and Linux.
Check or update Claude Code and Codex across machines, run GitHub commands as a bot, create ZIP files and convert videos with FFmpeg.

## Start here

Clone this repository and open PowerShell in its root folder.
For client commands, [build the Rust worker once](Docs/Vtilities%20-%20Installation.md#build-the-client-worker)
or copy a matching binary from a trusted build.

```powershell
./Build-AiCli.ps1
./ai-version.ps1
./ai-update.ps1 -WhatIf
./ai-update.ps1 -Tool codex
```

The default target is the local machine. Updates use the native clients that you already installed.
See [Installation](Docs/Vtilities%20-%20Installation.md) to add WSL or SSH targets.
For .NET libraries, see [NuGet releases](Docs/Vtilities%20-%20NuGet.md) to validate packages and resume a partial upload.

## Commands

| Command | Purpose |
| --- | --- |
| `./ai-version.ps1` | Read client versions without an update. |
| `./ai-update.ps1` | Update installed clients and read their versions again. |
| `./Update-ClaudeCode.ps1` | Update Claude Code only by default. |
| `./Setup-AiCli.ps1` | Install a missing Codex client on a supported Linux target. |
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
