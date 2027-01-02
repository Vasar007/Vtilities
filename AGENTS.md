# Vtilities

- Keep the repository name Vtilities. Use the short prefix `vtil-` for CLI commands and their aliases, for example `vtil-ai`.
- Keep shared code under `Sources` and thin commands at the root. Use PascalCase folder names.
- Use PowerShell 7 for the toolkit. Explain the benefit of each new runtime or dependency.
- Keep host aliases, credentials, backups and local policy files out of Git.
- Keep the client display separate from process execution. A lost reply never permits a second update.
- Use argument arrays and literal paths. Protect input files and reject existing output files.
- Update the matching guide in `Docs` with each behavior change.
- Run `./Tests/Run.ps1` and `python -m unittest discover -s Tests -p '*_test.py'` from the repository root.
- Test each failure with a fixture. Never contact live hosts from CI.
- See [Testing](Docs/Vtilities%20-%20Testing.md) for dependencies and platform checks.
