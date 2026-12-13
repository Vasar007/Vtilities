#requires -Version 7.0
[CmdletBinding(SupportsShouldProcess)]
param(
    [string[]]$Target,
    [ValidateSet('claude','codex')]
    [string[]]$Tool,
    [ValidateSet('Version','Update','Install')]
    [string]$Action = 'Update',
    [switch]$InstallMissingCodex,
    [string]$ConfigPath,
    [switch]$Sequential,
    [ValidateRange(1,32)][int]$ThrottleLimit,
    [ValidateRange(1,3600)][int]$TimeoutSeconds,
    [switch]$Plain,
    [switch]$PassThru
)
$PSBoundParameters.Action = $Action
if (!$PSBoundParameters.ContainsKey('Tool')) { $PSBoundParameters.Tool = @('claude') }
& "$PSScriptRoot/Sources/AiCli/Run.ps1" @PSBoundParameters
exit $LASTEXITCODE
