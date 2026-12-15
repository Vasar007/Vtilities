# GitHub App permissions

## Default access

The launcher uses an installation token for the app. It checks the login and requests revocation after each CLI command.
The default MCP session manages its own installation tokens.

| Repository permission | Access |
| --- | --- |
| Issues and pull requests | Read and write |
| Contents, checks, actions, commit statuses and metadata | Read |

## External access

The optional [external repository list](Vtilities%20-%20GitHub%20Bot.md#external-repositories) applies to ordinary bot commands and explicit MCP sessions.
For each external target, the launcher asks GitHub for the installation on that repository.
It compares the app ID, slug and account, then requests the permissions above for that repository alone.
If the token covers another repository or grants extra permissions, the launcher refuses to use it.
The launcher requests revocation when the command or session ends.
External access grants no permission to merge or publish releases.

## Choose repositories

For merges and releases, the local profile uses two independent lists. Both start empty.
Use exact repository names to limit an operation. To include current and future repositories of the configured owner, use `owner/*`.
The launcher rejects other owners and partial name patterns. Each command targets one repository.
Both lists limit the app only. With the [owner default](Vtilities%20-%20GitHub%20Bot.md#owner-default), an agent can also publish with the personal login.

```json
{
  "merge_repos": ["example-owner/*"],
  "release_repos": ["example-owner/tool"]
}
```

In the controller profile, `approved_permissions` can record extra permissions that the owner already granted to the installation.
Setup rejects unknown grants. Keep the installation small. The local profile cannot limit another program with the same private key.
The MCP server uses its own tokens and exposes a fixed tool list.

## Merge a pull request

Leave `merge_repos` empty to keep merges off.
For [GitHub merge access](https://docs.github.com/en/rest/pulls/pulls#merge-a-pull-request), the app needs write access to Contents.
Grant this permission only after a review. The permission covers code changes in every repository in the installation.
A local list limits the launcher. It cannot restrict another program with the same private key.
For stronger isolation, keep the installation small or use a separate app.

1. Set `merge_repos` on each authorized host and the controller.
2. In GitHub App permissions, set Contents to read and write. Approve the installation update on GitHub.
3. Get explicit permission for full mode. Check the repository, pull request number and full commit ID.

```powershell
./Invoke-GitHubBot.ps1 gh --mode full pr merge 42 --repo example-owner/tool --squash --match-head-commit $sha
```

The launcher requests a write token for one repository. Ordinary CLI commands keep read access to Contents.
The check covers the head commit, CI, reviews, unresolved threads, draft status and merge state.
The launcher refuses queued changes and admin overrides. GitHub enforces branch rules at merge time.
If GitHub does not return a result, read the pull request before another attempt. The launcher never retries a merge.

## Publish a release

Add the repository to `release_repos`. Approve the release and the exact commit before you select full mode.
The [release endpoint](https://docs.github.com/en/rest/releases/releases#create-a-release) needs Contents write access.
The launcher uses a separate token for the named repository. It does not request Workflows write access.

```powershell
./Invoke-GitHubBot.ps1 gh --mode full release create v1.2.3 --repo example-owner/tool --target $sha --title "Version 1.2.3" --notes-file ./notes.md
```

The target must be the current head of the default branch. The version must be a stable version such as `v1.2.3`.
The launcher requires a successful GitHub Actions suite and a successful check. If every job skipped, the command stops.
The check also stops on an existing tag or release.
The launcher creates the tag at the exact commit before it publishes. If another publisher takes the tag first, the command stops.
If publication fails after tag creation, the tag stays in the repository. Inspect the tag and release before any manual recovery.
It reads the published notes, author and tag back. If a response is lost, check GitHub before another attempt.

## Personal projects

The [personal project API](https://docs.github.com/en/rest/projects/items#add-item-to-user-owned-project) rejects installation tokens for new items.
For new pull requests, choose **Workflows**, **Auto-add to project**, the target repository and the filter `is:pr`.
Save and enable the workflow. [Automatic addition](https://docs.github.com/en/issues/planning-and-tracking-with-projects/automating-your-project/adding-items-automatically) does not import old items immediately.
Use the project UI to add an existing item. The launcher does not switch accounts to add it.
