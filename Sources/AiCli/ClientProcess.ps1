function Start-ClientProcess {
    param([string]$Path, [string[]]$Arguments)
    $proc = [Diagnostics.Process]::new()
    $info = $proc.StartInfo
    $info.FileName = $Path
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardInput = $info.RedirectStandardOutput = $info.RedirectStandardError = $true
    $info.StandardOutputEncoding = $info.StandardErrorEncoding = [Text.UTF8Encoding]::new($false)
    $info.StandardInputEncoding = [Text.UTF8Encoding]::new($false)
    $info.Environment['CODEX_NON_INTERACTIVE'] = '1'
    # Some hosts omit OS. The Windows Codex installer reads it before any update.
    if ($IsWindows -and !$info.Environment['OS']) { $info.Environment['OS'] = 'Windows_NT' }
    foreach ($arg in $Arguments) { $info.ArgumentList.Add($arg) }
    try { $null = $proc.Start() }
    catch { $proc.Dispose(); throw }

    $streams = @($proc.StandardOutput, $proc.StandardError)
    $session.Process = $proc
    $session.Streams = $streams
    $session.Reads = @{ 0 = $streams[0].ReadLineAsync(); 1 = $streams[1].ReadLineAsync() }
}

function Close-ClientSession {
    if (!$session.Process) { return }
    $proc = $session.Process
    try {
        try { $proc.StandardInput.Close() } catch [IO.IOException] { Write-Verbose $_ }
        if (!$proc.WaitForExit(500)) {
            $proc.Kill($true)
            $null = $proc.WaitForExit(2000)
        }
    } finally {
        $proc.Dispose()
        $session.Clear()
    }
}

function Open-ClientSession {
    $bash = [IO.File]::ReadAllText("$PSScriptRoot/ClientSession.sh").Replace("`r",'')
    if ($Site.User -and ($Site.User -isnot [string] -or $Site.User -cnotmatch '\A[a-z_][a-z0-9_-]*\z')) {
        throw 'Invalid user name.'
    }
    $user = if ($Site.User) { $Site.User } elseif ($Site.Kind -eq 'SSH') { 'agent' } else { '-' }
    switch ($Site.Kind) {
        SSH {
            if ($Site.Host -isnot [string] -or $Site.Host -cnotmatch '\A[a-zA-Z0-9_][a-zA-Z0-9._-]*\z') {
                throw 'Invalid SSH alias.'
            }
            $ssh = if ($IsWindows) { "$env:SystemRoot\System32\OpenSSH\ssh.exe" } else { 'ssh' }
            $quoted = $bash.Replace("'", "'`"'`"'")
            Start-ClientProcess $ssh @(
                '-T','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=15',
                '-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3',$Site.Host,
                "bash -c '$quoted' ai $user"
            )
        }
        WSL { Start-ClientProcess 'wsl.exe' @('--cd','~','-e','bash','-c',$bash,'ai',$user,'','wsl') }
        Local { Start-ClientProcess 'bash' @('-c',$bash,'ai',$user,[string]$Site.BinDirectory) }
        default { throw 'Unknown target type.' }
    }
}

function Start-WindowsClient {
    param([string]$Operation)
    $exe = if ($Site.BinDirectory) { "$($Site.BinDirectory)/$client.exe" }
           elseif ($client -eq 'claude') { "$HOME\.local\bin\claude.exe" }
           else { "$env:LOCALAPPDATA\Programs\OpenAI\Codex\bin\codex.exe" }
    $option = if ($Operation -eq 'version') { '--version' } else { 'update' }
    if (Test-Path -LiteralPath $exe -PathType Leaf) {
        Start-ClientProcess $exe @($option)
    } elseif ($Site.BinDirectory -and (Test-Path -LiteralPath "$($Site.BinDirectory)/$client.ps1")) {
        Start-ClientProcess "$PSHOME/pwsh.exe" @('-NoProfile','-File',"$($Site.BinDirectory)/$client.ps1",$option)
    } else {
        $result.Lines.Add('MISSING')
        return
    }
    $session.Process.StandardInput.Close()
}

function Invoke-ClientRequest {
    param([string]$Operation)
    $result.Lines.Clear()
    $result.TransportError = ''
    $result.ExitCode = 0
    $result.Complete = $false
    if ($windowsClient) {
        Start-WindowsClient $Operation
        if (!$session.Process) { return }
    } else {
        if (!$session.Process) { Open-ClientSession }
        $session.Process.StandardInput.Write("$client $Operation`n")
        $session.Process.StandardInput.Flush()
    }

    $timer = [Diagnostics.Stopwatch]::StartNew()
    $reads = $session.Reads
    while ($reads.Count) {
        $remaining = $result.Timeout - $timer.ElapsedMilliseconds
        if ($remaining -le 0) { throw [IO.IOException]::new("The $Operation command timed out.") }
        # Return control to PowerShell regularly so that Ctrl+C can stop a quiet client.
        $slice = [Math]::Min(200, [int]$remaining)
        if ([Threading.Tasks.Task]::WaitAny([Threading.Tasks.Task[]]$reads.Values, $slice) -lt 0) { continue }
        foreach ($index in @($reads.Keys)) {
            if (!$reads[$index].IsCompleted) { continue }
            $line = $reads[$index].GetAwaiter().GetResult()
            if ($null -eq $line) { $reads.Remove($index); continue }
            $reads[$index] = $session.Streams[$index].ReadLineAsync()
            if (!$windowsClient -and $index -eq 0) {
                if ($line -cmatch '^E:(\d+)$') {
                    $result.ExitCode = [int]$Matches[1]
                    $result.Complete = $true
                    return
                }
                if (!$line.StartsWith('L:')) { continue }
                $line = $line.Substring(2)
            }
            $line = $line -replace '(?:\x1b\[|\x9b)[0-9;?]*[ -/]*[@-~]', '' -replace '[\x00-\x1f\x7f-\x9f]', ''
            if (!$line.Trim()) { continue }
            if (!$windowsClient -and $index -eq 1) { $result.TransportError = $line }
            if ($result.Lines.Count -ge 32) { $result.Lines.RemoveAt(0) }
            $result.Lines.Add($line.Substring(0,[Math]::Min(1024,$line.Length)))
            if ($Operation -ne 'version' -and $line -match $result.Pattern -and $result.Candidate -ne $Matches[1]) {
                $result.Candidate = $Matches[1]
                Write-ClientEvent $stage $result.Candidate
            }
        }
    }
    while (!$session.Process.HasExited) {
        $remaining = $result.Timeout - $timer.ElapsedMilliseconds
        if ($remaining -le 0) { throw [IO.IOException]::new("The $Operation command timed out.") }
        $null = $session.Process.WaitForExit([Math]::Min(200, [int]$remaining))
    }
    $result.ExitCode = $session.Process.ExitCode
    Close-ClientSession
    if (!$windowsClient) {
        $reason = if ($result.TransportError) { $result.TransportError } else { 'The connection closed.' }
        throw [IO.IOException]::new($reason)
    }
}
