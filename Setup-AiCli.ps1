#requires -Version 7.0
[CmdletBinding(SupportsShouldProcess)]
param(
    [string[]]$Target,
    [string]$ConfigPath,
    [switch]$Plain,
    [switch]$PassThru
)
& "$PSScriptRoot/Sources/AiCli/Run.ps1" -Tool codex -Action Install @PSBoundParameters
exit $LASTEXITCODE
