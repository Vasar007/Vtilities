# Vtilities installation

## Requirements

The AI CLI runs on Windows and Linux without PowerShell, Python or a repository checkout.
For the other tools, use PowerShell 7 from a trusted checkout.

| Target | Requirements |
| --- | --- |
| Local Windows | Native Claude Code in `~/.local/bin` and Codex in `%LOCALAPPDATA%/Programs/OpenAI/Codex/bin` |
| Linux or WSL | A regular user, Bash, flock and native clients in `~/.local/bin` |
| SSH | OpenSSH, a trusted host key, a key for unattended login and a Linux account |
| [Video](#video) | FFmpeg on PATH with the selected encoder |
| 7-Zip archives | The `7z` program on PATH |

## Standalone AI CLI

In a successful [CI run](https://github.com/Vasar007/Vtilities/actions/workflows/CI.yml), open Artifacts.
Download `vtilities-ai-Windows-x64` or `vtilities-ai-Linux-x64`. Extract the archive.
Compare the executable's SHA-256 with `SHA256SUMS`. On Linux, run `chmod +x vtilities-ai`.
Copy the executable to a directory on PATH or run it by path. Try `vtilities-ai --help` and `vtilities-ai versions`.
Select one installed client with `--tool claude` or `--tool codex`.

Only the machine running the command needs the executable.
The CLI embeds its Bash session for Linux, WSL and SSH. Use the system SSH client for configured hosts.
See [Client updates](Vtilities%20-%20Client%20Updates.md) for examples and exit codes.

### Build from source

Use Rust 1.89 or later with Cargo and a linker. For Windows x64, use the MSVC C++ build tools and Windows SDK.
From the repository root, run the build helper in PowerShell 7.

```powershell
./Build-AiCli.ps1
```

The helper builds a Windows x64 executable with the C runtime linked statically or a Linux x64 executable for glibc.
It places the result in `.local/AiCli/release`. CI uses the Linux musl target for distribution.
For a source build without PowerShell, use Cargo from the repository root.

```text
cargo build --release --locked --manifest-path Sources/AiCli/Cargo.toml
```

Cargo writes the host build to `Sources/AiCli/target/release`. It can require the host C runtime.
Replace the single executable to update the CLI. Running a command never starts a build.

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
4. For WSL on Windows, use the default distribution and a regular account. On Linux, remove the WSL entry.
5. Run `vtilities-ai versions --all`. Resolve missing clients and login errors before an update.

The file replaces the default list. Keep a Local entry to include this computer.
The optional `Aliases` array supplies extra names for `--target`.
Use `--config FILE` to select a different local file. Keep machine details outside the checkout.

## Install a missing client

For a Linux target called Server, run `vtilities-ai install codex --target Server --dry-run` first.
Remove `--dry-run` to proceed. The target needs curl, mktemp and sh to run the official installer over HTTPS.
The command leaves an existing installation alone. It does not install Claude Code.

## Optional access policy

The separate `Sources/AiCli/Setup/Set-CodexAccess.py` helper needs Python 3.11 or later.
It previews a policy for a local TOML file. No other command calls it.
The optional `--apply` flag disables the sandbox and approval prompts. This grants commands full access as your user.
The helper refuses a conflicting policy and saves a backup before it replaces a file.
Keep that backup private. Restore it to undo the change.
