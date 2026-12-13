#requires -Version 7.0
[CmdletBinding()]
param(
    [string[]]$Target,
    [ValidateSet('claude','codex')]
    [string[]]$Tool,
    [string]$ConfigPath,
    [switch]$Sequential,
    [ValidateRange(1,32)][int]$ThrottleLimit,
    [ValidateRange(1,3600)][int]$TimeoutSeconds,
    [switch]$Plain,
    [switch]$PassThru
)
& "$PSScriptRoot/Sources/AiCli/Run.ps1" -Action Version @PSBoundParameters
exit $LASTEXITCODE
