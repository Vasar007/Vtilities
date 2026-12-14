#requires -Version 7.3
$ErrorActionPreference = 'Stop'
$entry = 'bot.py'
$forward = @($args)
if ($forward.Count -and $forward[0] -eq '-Setup') {
    $entry = 'setup.py'
    $forward = @($forward | Select-Object -Skip 1)
}

$plan = & "$PSScriptRoot/Sources/GitHubBot/Resolve-InstallPath.ps1"
$path = Join-Path $plan.Directory $entry
if (![IO.File]::Exists($path)) { throw "Run Install-GitHubBot.ps1 before you use '$entry'." }
$python = Get-Command python3 -CommandType Application -ErrorAction Stop | Select-Object -First 1
$PSNativeCommandArgumentPassing = 'Standard'
$PSNativeCommandUseErrorActionPreference = $false
& $python.Source -I -B $path @forward
exit $LASTEXITCODE
