#requires -Version 7.0
[CmdletBinding(SupportsShouldProcess)]
param(
    [string[]]$Target,
    [ValidateSet('claude','codex')]
    [string[]]$Tool,
    [switch]$InstallMissingCodex,
    [string]$ConfigPath,
    [switch]$Sequential,
    [ValidateRange(1,32)][int]$ThrottleLimit,
    [ValidateRange(1,3600)][int]$TimeoutSeconds,
    [switch]$Plain,
    [switch]$PassThru
)
& "$PSScriptRoot/Sources/AiCli/Run.ps1" -Action Update @PSBoundParameters
exit $LASTEXITCODE
