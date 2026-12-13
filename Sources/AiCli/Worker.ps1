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
. "$PSScriptRoot/ClientProcess.ps1"
$session = @{}
$windowsClient = $IsWindows -and $Site.Kind -eq 'Local'
$versionNumber = '\d+\.\d+\.\d+(?:[-+][\w.+-]+)?'
$candidatePattern = @{
    codex = "^\s*(?:==>\s+)?(?:Updating Codex CLI from v?$versionNumber to|Resolved version:)\s+v?($versionNumber)\s*$"
    claude = "^\s*(?:(?:Successfully )?Updat(?:ing|ed)(?: Claude Code)?(?: from v?$versionNumber)? to(?: version)?|(?:Latest|New) version:)\s+v?($versionNumber)(?:\.{1,3}|\u2026)?\s*$"
}
$allowInstall = $InstallMissingCodex -or $Action -eq 'Install'
$timeout = $TimeoutSeconds * 1000

function Write-ClientEvent {
    param([string]$Status, [string]$Version, [string]$Message, [string]$Detail)
    [pscustomobject]@{
        Target = $Site.Name
        Tool = $client
        Before = $before
        Version = $Version
        Status = $Status
        Message = $Message
        Detail = $Detail
    }
}

function Get-ClientFailure {
    param([string]$Operation)
    $reason = "The $Operation command exited with code $($result.ExitCode)."
    if (!$result.Lines.Count) { return $reason }
    $last = $result.Lines[-1].Trim()
    if ($last -match 'token|password|bearer |secret|authorization|api[_-]?key|://') { return $reason }
    return "$reason $($last.Substring(0,[Math]::Min(140,$last.Length)))"
}

function Read-ClientVersion {
    for ($attempt = 0; ; $attempt++) {
        try {
            Invoke-ClientRequest version
            break
        } catch [IO.IOException] {
            Close-ClientSession
            if ($Site.Kind -ne 'SSH' -or $attempt -ge 2 -or
                $_.Exception.Message -match 'Permission denied|host key|wrong user|bad configuration') { throw }
            Write-ClientEvent Retrying $result.Candidate $_.Exception.Message
            Start-Sleep -Seconds (1 -shl $attempt)
        }
    }
    if ($result.ExitCode) { throw (Get-ClientFailure version) }
    $pattern = if ($client -eq 'codex') { "^codex-cli ($versionNumber)$" }
               else { "^($versionNumber) \(Claude Code\)$" }
    foreach ($line in $result.Lines) {
        if ($line.Trim() -match $pattern) { $result.Version = $Matches[1]; return }
    }
    if ($result.Lines -contains 'MISSING') { $result.Version = ''; return }
    throw 'The client did not report a valid version.'
}

function Invoke-ClientUpdate {
    $before = ''
    $result = @{
        Lines = [Collections.Generic.List[string]]::new()
        Candidate = ''
        Pattern = $candidatePattern[$client]
        Timeout = $timeout
    }
    Write-ClientEvent Checking
    try {
        Read-ClientVersion
        $before = $result.Version
        if (!$before) {
            if ($windowsClient -or $client -ne 'codex' -or $Action -eq 'Version' -or !$allowInstall) {
                Write-ClientEvent Missing '' 'The client is missing.'
                return
            }
            $operation = 'install'
            $stage = 'Installing'
        } elseif ($Action -ne 'Update') {
            Write-ClientEvent OK $before
            return
        } else {
            $operation = 'update'
            $stage = 'Updating'
        }
    } catch {
        if (!$result.Complete) { Close-ClientSession }
        Write-ClientEvent Failed '' $_.Exception.Message ($result.Lines -join "`n")
        return
    }

    Write-ClientEvent $stage
    $interrupted = $false
    try {
        Invoke-ClientRequest $operation
        if ($result.ExitCode) { throw (Get-ClientFailure $operation) }
    } catch [IO.IOException] {
        # The installer can outlive a broken connection. Never send the write again.
        $interrupted = $true
        Close-ClientSession
        Write-ClientEvent Retrying $result.Candidate $_.Exception.Message
    } catch {
        if (!$result.Complete) { Close-ClientSession }
        Write-ClientEvent Failed '' $_.Exception.Message ($result.Lines -join "`n")
        return
    }
    $detail = $result.Lines -join "`n"
    Write-ClientEvent Verifying $result.Candidate
    try {
        Read-ClientVersion
        if (!$result.Version) { throw 'The client is missing after the update.' }
        if ($result.Candidate -and $result.Version -ne $result.Candidate) {
            throw "Expected $($result.Candidate). Found $($result.Version)."
        }
        if ($interrupted -and $result.Version -eq $before) {
            throw 'The connection closed before the update result arrived.'
        }
        $status = if (!$before) { 'Installed' }
                  elseif ($before -eq $result.Version) { 'Unchanged' } else { 'Updated' }
        Write-ClientEvent $status $result.Version '' $detail
    } catch {
        if (!$result.Complete) { Close-ClientSession }
        Write-ClientEvent Unverified '' $_.Exception.Message "$detail`n$($result.Lines -join "`n")"
    }
}

$mutex = $null
$locked = $false
try {
    if ($windowsClient -and $Action -ne 'Version') {
        $lockName = 'Local\Vtilities.ClientUpdate'
        if ($Site.BinDirectory) {
            # Isolate test clients from a real update and from other test runs.
            $lockName += '.' + [StringComparer]::OrdinalIgnoreCase.GetHashCode($Site.BinDirectory)
        }
        $mutex = [Threading.Mutex]::new($false, $lockName)
        try { $locked = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
    }
    foreach ($client in 'claude','codex') {
        if ($client -notin $Tool) { continue }
        if ($mutex -and !$locked) { Write-ClientEvent Failed '' 'An update is in progress.' }
        else { Invoke-ClientUpdate }
    }
} finally {
    if ($session.Process) { Close-ClientSession }
    if ($locked) { $mutex.ReleaseMutex() }
    if ($mutex) { $mutex.Dispose() }
}
