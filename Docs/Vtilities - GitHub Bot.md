# GitHub bot for coding agents

The launcher uses GitHub CLI for bot work. A local GitHub MCP server can serve the bot only when the CLI executable is missing.
The local profile selects the default author in the instructions: the app or the owner account.
The launcher never changes the active CLI account or global Git configuration.

## Before installation

- Use PowerShell 7.3 or later. This version preserves quotes and empty arguments across the native command boundary.
- Use Python 3.11 or later. The standard library reads TOML, checks file hashes and calls the platform credential stores.
- Use Node.js with RSA support. It signs short requests in memory without an extra Python package.
- Install GitHub CLI in its standard location. The [GitHub MCP server](https://github.com/github/github-mcp-server/releases/tag/v2.3.0) needs a separate binary.
- Install both Claude Code and Codex. Start each client once to create its configuration.

Use a Windows PC for registration. Linux targets need SSH or WSL and systemd credentials.
Use a private working folder outside Git for each installation.
Do not place keys, credentials, downloaded programs or personal configuration in the checkout.

## Set up the profile

1. Copy [the example](../Templates/GitHubBot.example.json) to `~/.vtilities/GitHubBot.json` on each host.
2. Set `owner`, `app_name` and `slug` to the account, display name and GitHub App slug.
3. Set `credential_prefix` to a unique name. Keep the existing prefix for an upgrade.
4. Set `connector_id` to the GitHub connector ID from the local Codex app list. This disables that personal connector in Codex.
5. Set `install_dir` to a path relative to the home folder. Use the same relative path on each host.
6. Set `bot_id` to the numeric ID of the bot user. For a new registration, omit it until setup reports the ID.
7. Set `default_identity` to `bot` or `owner`. See [Choose the default identity](#choose-the-default-identity).
8. Leave `merge_repos` and `release_repos` empty until you approve [merges or releases](#optional-squash-merge).
9. To use the app on another account, add [external repositories](#external-repositories) to the local profile on that host.

Run the following commands in the checkout on each host. To update the installed Python files, add `-Update`.
The installer preserves credentials and local data. The launcher runs the installed copy.
After an upgrade, run `./Invoke-GitHubBot.ps1 configure` on each configured host to replace the old rules with a command reference.
The controller can also update those rules with `-Setup --hosts` and the target names.

```powershell
./Install-GitHubBot.ps1 -WhatIf
./Install-GitHubBot.ps1
```

Only hosts without a bot CLI need the fallback. On those hosts, extract the Windows or Linux x86-64 executable from GitHub MCP Server 2.3.0 into the installation folder.
The launcher checks the binary against the pinned hash before use.
On Linux without a system CLI, place the [GitHub CLI 2.106.0](https://github.com/cli/cli/releases/tag/v2.106.0) Linux x86-64 binary there as `gh`.

## Register and connect

Run `./Invoke-GitHubBot.ps1 -Setup` on Windows. The browser opens the [GitHub registration form](https://docs.github.com/en/apps/sharing-github-apps/registering-a-github-app-from-a-manifest).
Create the app once. Install it on the owner account and select the repositories it needs.
Set the reported bot ID in each profile and repeat setup. Setup reuses the app and key.
If registration stops with `app.pending`, check the registration on GitHub before another attempt.
Review the unused key before you remove the marker. Never register a second app to fix an access error.

Setup disables the personal GitHub integrations and adds rules to the clients.
With the CLI installed, setup and status check the bot login and read a repository through `gh api`.
Only a missing executable selects MCP. An authentication error, a failed command or a failed integrity check stops the operation.
Use `gh api` when a dedicated CLI command is missing. Never replay a failed write through MCP.

Run `configure` after installing or removing the CLI. It removes the launcher's own GitHub MCP entries when the CLI is present.
Without the CLI it registers the fallback in both clients. Review any custom GitHub server entries before running setup.
Restart both clients after an update.

## Choose the default identity

Run `./Invoke-GitHubBot.ps1 instructions` before GitHub work or a commit.
On Linux, run `python3 -I -B "$HOME/<install_dir>/bot.py" instructions` with the install directory from the profile.
This offline command reads the current `default_identity` without opening a key or contacting GitHub.
Setup puts only the command reference in the personal files of Claude Code and Codex.
It does not change the launcher commands. Without `--as`, `gh` in the launcher always uses the app.

| Value | Default author in the output | Other author |
| --- | --- | --- |
| `bot` or no setting | The app through the CLI launcher | The owner account, for one action that the owner requests |
| `owner` | The owner account, through the plain GitHub CLI | The app, for work that the owner assigns to it |

Each host reads its own profile. The controller does not copy this setting to a target.
To change the default, edit the profile on that host. Run `instructions` again to check the result.
The `status` action prints the default identity of the host.

Setup replaces only the rules that it wrote for the current profile values. It keeps the other text of the file.
If the file holds edited rules or a second copy, the command stops with "The GitHub instructions changed".
Review the differences before you restore the original block and run `configure` again.

### Owner default

The rules tell an agent to publish as the owner with the plain GitHub CLI. Sign in to the CLI as the owner on each host.
Before each write, the agent runs `gh api user --jq .login` and continues only on an exact match.
On WSL without a local login, the rules select the Windows `gh.exe`. That program needs Windows paths for its file arguments.
New commits keep the Git identity of the owner. The bot name and email apply only to a commit that the owner assigns to the bot.

The launcher cannot check a plain CLI command. Review these limits before you select `owner`:

- The personal login can do everything that the CLI token of the owner permits. `merge_repos`, `release_repos` and the command list of the launcher do not limit it.
- The merge and release checks of the launcher do not run. The rules tell the agent to make the same checks first.
- The local MCP server still uses the app. A write through MCP publishes as the bot.
- A personal login can approve a pull request from the bot. The rules forbid each approval by an agent.
- Setup still disables the personal GitHub connector in Codex and the GitHub plugin in Claude Code.

## Test the bot login

Use this check to verify the identity. A failed check never authorizes MCP.
For the bot, run this command from the checkout.

```powershell
./Invoke-GitHubBot.ps1 gh auth status --active --hostname github.com
```

The launcher treats this command as `gh whoami`. It asks GitHub for the login and compares it with the expected bot.
On a match, it prints only the login and exits with code 0. On failure, stop. Never switch accounts.
Both flags are optional and can appear in either order. Use the long names and a space before the host.
The launcher rejects other hosts, extra flags and other `auth` commands.
It never forwards this command to the GitHub CLI account manager.

For personal work, run the ordinary GitHub CLI sign-in test outside the launcher. This test does not support `--as`.
Do not use the bot MCP server as a fallback for a personal command.

## Use one identity at a time

```powershell
./Invoke-GitHubBot.ps1 gh whoami
./Invoke-GitHubBot.ps1 gh pr list --json number,title --limit 5
./Invoke-GitHubBot.ps1 gh --as example-owner whoami
./Invoke-GitHubBot.ps1 gh whoami
```

For `--as`, sign in to the local GitHub CLI as the configured owner.
With the bot default, only an explicit request from the owner permits `--as` for that action. The launcher cannot inspect a chat.
It checks the login before each command. On failure, stop. The MCP server always uses the app.
With `--as`, the launcher supports issue and pull request commands. For a discussion, use `discussion create` with
`--repository-id`, `--category-id`, `--title` and `--body`. It refuses raw API calls and merges.

For `pr create`, pass `--head` and an existing remote branch. Git transfers and signatures use separate credentials.
A PR request does not change commit authors. With the bot default, the instructions give each new agent commit the bot name and email.
Preserve existing authors and signing requirements. A request to use the other account applies only to the named operation.

## External repositories

The other account must install the same GitHub App and grant access to the repository.
Add the repository to `external_repos` in your local profile. Keep this list outside Git.
An empty or missing list keeps the original installation for all CLI commands.

```json
{
  "external_repos": ["example-team/tool"]
}
```

Use an exact name when possible. The rule `example-team/*` covers every current and future repository
that the app can access on that account. The launcher compares names without regard to case.
It refuses an unlisted external target, an inactive installation or a different app.
It never retries a failed command with another identity.

```powershell
./Invoke-GitHubBot.ps1 gh pr list --repo example-team/tool
./Invoke-GitHubBot.ps1 gh api repos/example-team/tool/branches
./Invoke-GitHubBot.ps1 serve --repo example-team/tool
```

For the CLI, specify one repository with `--repo` or `-R` before other flags.
The launcher rejects ambiguous targets. For `gh api`, put the repository endpoint first.
The launcher does not infer a target from the working directory, a GraphQL query or a pull request URL.
Commands without an explicit target and commands for the configured owner keep the original installation.

Only when the bot CLI is absent, start a separate MCP stdio session with `serve --repo` for one external repository.
The launcher gives this session a token for that repository and keeps the app key out of the child process.
Restart the session when the token expires after one hour. Plain `serve` keeps automatic renewal on the original installation.
See [GitHub App permissions](Vtilities%20-%20GitHub%20Permissions.md#external-access) for the limits.

## Keys and recovery

Set `hosts` only on the controller. Each key in the map is an SSH alias or a local name for a WSL target.
Set `hostname` and `user` to the exact remote values. For WSL, set `distribution` to the distribution name.
Each host needs its own [private key](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/managing-private-keys-for-github-apps).
Run the following commands on Windows with your target name and downloaded file.

```powershell
./Invoke-GitHubBot.ps1 -Setup --key buildhost "$HOME/Downloads/new-key.pem"
./Invoke-GitHubBot.ps1 -Setup --check --hosts buildhost
./Invoke-GitHubBot.ps1 status
```

Windows uses Credential Manager. Linux normally uses `systemd-creds --user`.
Compare the public fingerprints before you revoke an old key. Keep the downloaded file until the checks pass.
The host that holds a private key can request all permissions of the app installation. Protect host backups.

For an older Linux host, see [Boot recovery](Vtilities%20-%20GitHub%20Boot%20Recovery.md).

## Optional squash merge

Only a request for full mode permits a merge. See [Merge and project access](Vtilities%20-%20GitHub%20Permissions.md).
Run the [offline tests](Vtilities%20-%20Testing.md) after changes.

## Rollback

Install the previous trusted version with `-Update`. Keep the local profile, installation data and credential stores.
To stop access, suspend the installation on GitHub. Remove the local server with `claude mcp remove github -s user`.
Remove the matching server and app sections from the Codex configuration and the generated GitHub rules from both clients.
Before you enable personal tools again, check the account that will publish future changes.
