# Vtilities installation

## Requirements

Use PowerShell 7 on the computer that starts the commands. Run the scripts from a trusted checkout.
You can add the repository root to your user PATH. The subfolders do not need PATH entries.
On Linux, use `pwsh -File ./ai-version.ps1` from a Bash prompt.

| Target | Requirements |
| --- | --- |
| Local Windows | Native Claude Code in `~/.local/bin` and Codex in `%LOCALAPPDATA%/Programs/OpenAI/Codex/bin` |
| Linux or WSL | A regular user, Bash, flock and native clients in `~/.local/bin` |
| SSH | OpenSSH, a trusted host key, a key for unattended login and a Linux account |
| [Video](#video) | FFmpeg on PATH with the selected encoder |
| 7-Zip archives | The `7z` program on PATH |

If you have only one client, select it with `-Tool claude` or `-Tool codex`.
Use `./Import-Vtilities.ps1 -Force` to reload the module after a change.

## Build the client worker

Only the client commands need this worker. Build it on the machine that starts the commands.
Use stable Rust 1.88 or later with Cargo and a linker. On Windows with MSVC, use the C++ build tools and Windows SDK.
Run this command from the repository root.

```powershell
./Build-AiCli.ps1
```

Cargo downloads the dependencies in [Cargo.lock](../Sources/AiCli/Cargo.lock) on the first build.
The output is `.local/AiCli/release/vtilities-ai` on Linux and `.local/AiCli/release/vtilities-ai.exe` on Windows.
For another machine with the same OS, architecture and compatible system libraries, copy just that binary
to the same path in a checkout of the same commit. On Linux, keep the execute bit.

The PowerShell commands start this file directly. They never run Cargo or download a worker.
After a change to the worker or its embedded Bash script, rebuild or replace the binary.
You need no Rust tools on the target machines or on a machine that uses the copied binary.

## File operations

`Remove-ItemSafe` asks for approval. To remove a folder with content, you must also pass `-Recurse`.
For unattended use, first test the exact path with `-WhatIf`. Only then consider `-Confirm:$false`.
The helper refuses drive roots, the home folder, the current folder and their parents. Use direct paths without links.
On Windows, use full local names. The helper rejects network paths, device paths and ambiguous short names.
Archive commands never remove the input. Check the archive before a separate cleanup.

## Video

Import the commands and preview the paths from the repository root.
PowerShell starts FFmpeg directly when you remove `-WhatIf`.

```powershell
./Import-Vtilities.ps1 -Force
Compress-Video ./clip.mp4 short.mp4 5M -UseCpu -UseH264 -WhatIf
Convert-VideoFolder ./Clips -Resolution 1280:720 -UseCpu -UseH264 -WhatIf
```

Both commands accept MP4, MKV and AVI. They select the first video stream and skip cover art.
If a selected output stream has no packets, FFmpeg stops and the command discards the temporary file.
MP4 files start with the index for early playback. HEVC in MP4 uses the `hvc1` tag.
These commands process whole files. They do not cut time ranges or enforce an upload size limit.

The default is HEVC on NVIDIA hardware. Use `-UseH264` for H.264 and `-UseCpu` for software encoding.
FFmpeg must support the selected encoder. Use `-EnableLogging $true` for file and encoder details.

- `Compress-Video` resolves a relative output beside the input. The default bitrate is `20M`.
  It copies all audio tracks. With `-MergeAudioTracks` it mixes the first two into one AAC track.
  The mix lasts as long as the longer track. If either track is missing, the mix fails.
  For a single audio track, omit `-MergeAudioTracks`. Choose a new output file for every conversion.
- `Convert-VideoFolder` reads one folder and copies audio. It writes `Converted/Resized <name>` under the input folder.
  A relative `-OutputFolderPath` starts at the current PowerShell location.
  Use even dimensions. Without `-Resolution` the command needs a Windows display.
  It skips hidden files and existing outputs. It reports unreadable files and encoder errors after the other files finish.
  Correct the inputs and run it again.

## Add targets

1. Open [the sample](../Sources/AiCli/Targets.example.json) and copy it to `~/.vtilities/Targets.json`.
   If necessary, create the parent folder.
2. Keep only the machines you use. Each name must be unique. Use one entry per destination.
3. For SSH, set `Host` to an alias in your SSH configuration. Set `User` to the expected remote account.
   The default is `agent`. Use a string for the account name. Set up the host key and login before the first run.
4. For WSL on Windows, use the default distribution and a regular account.
5. Run `./ai-version.ps1`. Resolve any missing clients or login errors before an update.

The file replaces the default list. Keep the local entry to include this computer.
The optional `Aliases` array accepts earlier names for `-Target`.
Use `-ConfigPath` to select a different local file. Keep machine details outside the checkout.

## Install a missing client

For a Linux target called Server, run `./Setup-AiCli.ps1 -Target Server -WhatIf` first.
To proceed, repeat the command without `-WhatIf`. The installer needs curl and downloads the official Codex installer over HTTPS.
The command leaves an existing installation alone. It does not install Claude Code.
Use Git to update the toolkit itself.

## Optional access policy

The separate `Sources/AiCli/Setup/Set-CodexAccess.py` helper needs Python 3.11 or later.
It previews a policy for a local TOML file. No other command calls it.
The optional `--apply` flag disables the sandbox and approval prompts. This grants commands full access as your user.
The helper refuses a conflicting policy and saves a backup before it replaces a file.
Keep that backup private. Restore it to undo the change.
