#requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory)]$Site,
    [ValidateSet('claude','codex')][string[]]$Tool = @('claude','codex'),
    [ValidateSet('Version','Update','Install')][string]$Action = 'Version',
    [switch]$InstallMissingCodex,
    [ValidateRange(1,86400)][int]$TimeoutSeconds = 600
)

$ErrorActionPreference = 'Stop'
$clients = @('claude','codex' | Where-Object { $_ -in $Tool })
function Write-WorkerFailure {
    param([string]$Message)
    foreach ($client in $clients) {
        [pscustomobject]@{
            Target=$Site.Name; Tool=$client; Before=''; Version=''; Status='Failed'
            Message=$Message; Detail=''
        }
    }
}

$worker = Join-Path $PSScriptRoot '../../.local/AiCli/release/vtilities-ai'
if ($IsWindows) { $worker += '.exe' }
if (!(Test-Path -LiteralPath $worker -PathType Leaf)) {
    Write-WorkerFailure 'Missing AI client worker. Run ./Build-AiCli.ps1 from the repository root.'
    return
}
if ($null -ne $Site.User -and $Site.User -isnot [string]) {
    Write-WorkerFailure 'Invalid user name.'
    return
}
$request = @{
    target = $Site.Name
    kind = $Site.Kind.ToLowerInvariant()
    host = [string]$Site.Host
    user = [string]$Site.User
    bin = [string]$Site.BinDirectory
    pwsh = "$PSHOME/pwsh.exe"
    tools = $clients
    action = $Action.ToLowerInvariant()
    install = $InstallMissingCodex.IsPresent
    timeout = $TimeoutSeconds
}

$mutex = $null
$locked = $false
$process = [Diagnostics.Process]::new()
try {
    if ($IsWindows -and $Site.Kind -eq 'Local' -and $Action -ne 'Version') {
        $lockName = 'Local\Vtilities.ClientUpdate'
        if ($Site.BinDirectory) { $lockName += '.' + [StringComparer]::OrdinalIgnoreCase.GetHashCode($Site.BinDirectory) }
        $mutex = [Threading.Mutex]::new($false, $lockName)
        try { $locked = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
        if (!$locked) {
            Write-WorkerFailure 'An update is in progress.'
            return
        }
    }

    $info = $process.StartInfo
    $info.FileName = $worker
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardInput = $info.RedirectStandardOutput = $info.RedirectStandardError = $true
    $info.StandardInputEncoding = $info.StandardOutputEncoding = $info.StandardErrorEncoding = [Text.UTF8Encoding]::new($false)
    $null = $process.Start()
    try {
        $errors = $process.StandardError.ReadToEndAsync()
        $process.StandardInput.Write(($request | ConvertTo-Json -Compress))
        $process.StandardInput.Close()
        while ($true) {
            $read = $process.StandardOutput.ReadLineAsync()
            # Let PowerShell stop a quiet worker on Ctrl+C.
            while (!$read.Wait(200)) { continue }
            $line = $read.GetAwaiter().GetResult()
            if ($null -eq $line) { break }
            ConvertFrom-Json -InputObject $line
        }
        $process.WaitForExit()
        if ($process.ExitCode) { throw "AI client worker failed. $($errors.GetAwaiter().GetResult())" }
    } finally {
        if (!$process.HasExited) { $process.Kill($true); $process.WaitForExit() }
    }
} finally {
    $process.Dispose()
    if ($locked) { $mutex.ReleaseMutex() }
    if ($mutex) { $mutex.Dispose() }
}
