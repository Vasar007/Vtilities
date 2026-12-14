# GitHub App permissions

## Default access

The launcher uses an installation token for the app. It checks the login and requests revocation after each CLI command.
The local MCP server manages its own installation tokens.

| Repository permission | Access |
| --- | --- |
| Issues and pull requests | Read and write |
| Contents, checks, actions, commit statuses and metadata | Read |

## Merge a pull request

Leave `merge_repos` empty to keep merges off.
For [GitHub merge access](https://docs.github.com/en/rest/pulls/pulls#merge-a-pull-request), the app needs write access to Contents.
Grant this permission only after a review. The permission covers code changes in every repository in the installation.
A local list limits the launcher. It cannot restrict another program with the same private key.
For stronger isolation, keep the installation small or use a separate app.

1. Add exact names such as `example-owner/tool` to `merge_repos` on each authorized host and the controller.
2. In GitHub App permissions, set Contents to read and write. Approve the installation update on GitHub.
3. Get explicit permission for full mode. Check the repository, pull request number and full commit ID.

```powershell
./Invoke-GitHubBot.ps1 gh --mode full pr merge 42 --repo example-owner/tool --squash --match-head-commit $sha
```

The launcher requests a write token for one repository. Other CLI commands keep read access to Contents.
The check covers the head commit, CI, reviews, unresolved threads, draft status and merge state.
The launcher refuses queued changes and admin overrides. GitHub enforces branch rules at merge time.
If GitHub does not return a result, read the pull request before another attempt. The launcher never retries a merge.

## Personal projects

The [personal project API](https://docs.github.com/en/rest/projects/items#add-item-to-user-owned-project) rejects installation tokens for new items.
For new pull requests, choose **Workflows**, **Auto-add to project**, the target repository and the filter `is:pr`.
Save and enable the workflow. [Automatic addition](https://docs.github.com/en/issues/planning-and-tracking-with-projects/automating-your-project/adding-items-automatically) does not import old items immediately.
Use the project UI to add an existing item. The launcher does not switch accounts to add it.
