BeforeAll {
    & "$PSScriptRoot/../Build-AiCli.ps1"
    $script:worker = Join-Path $PSScriptRoot '../Sources/AiCli/Worker.ps1'
    function New-TestClient {
        param([string]$Name)
        if ($IsWindows) {
            Set-Content -LiteralPath "$bin/$Name.ps1" -Value @'
$name = [IO.Path]::GetFileNameWithoutExtension($PSCommandPath)
$state = "$PSScriptRoot/$name.state"
if (Test-Path "$PSScriptRoot/$name.disappear") {
    Rename-Item -LiteralPath $PSCommandPath -NewName 'offline.ps1'
}
if (Test-Path "$PSScriptRoot/$name.broken") {
    Set-Content -LiteralPath "$PSScriptRoot/$name.exe" -Value 'Invalid executable'
}
if (Test-Path "$PSScriptRoot/$name.progress") {
    [Console]::Write("Checking...`rcodex-cli 1.2.3-beta.1+build`r")
    exit 0
}
if (Test-Path "$PSScriptRoot/$name.slow") { Start-Sleep 30 }
$version = if (Test-Path $state) { Get-Content $state } else { '1.0.0' }
if ($args[0] -eq 'update') {
    if ($env:OS -ne 'Windows_NT') { exit 91 }
    Add-Content "$PSScriptRoot/$name.calls" 'update'
    if (Test-Path "$PSScriptRoot/$name.background") {
        $child = Start-Process -FilePath "$PSHOME/pwsh.exe" -WindowStyle Hidden -PassThru -ArgumentList @(
            '-NoProfile','-NonInteractive','-Command','Start-Sleep 30'
        )
        Set-Content "$PSScriptRoot/$name.pid" $child.Id
    }
    if (Test-Path "$PSScriptRoot/$name.beta") {
        'Updating to 1.0.1-beta.1...'
        Set-Content $state '1.0.1-beta.1'
        exit 0
    }
    if (Test-Path "$PSScriptRoot/$name.fail") {
        [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
        [Console]::Error.WriteLine("`e[31mDownload$([char]127)$([char]132) failed.`e[0m")
        exit 7
    }
    'Connecting to 10.0.0.1'
    if ($name -eq 'codex') { '==> Updating Codex CLI from 1.0.0 to 1.0.1' }
    if ($name -eq 'codex') { [Console]::Error.WriteLine('==> Resolved version: 1.0.1') }
    else { 'Updating from 1.0.0 to 1.0.1' }
    Set-Content $state '1.0.1'
} elseif ($name -eq 'codex') { "codex-cli $version" }
else { "$version (Claude Code)" }
'@
        } else {
            $file = "$bin/$Name"
            $script = @'
#!/usr/bin/env bash
version=1.0.0
if [[ -f $0.boundary ]]; then
    printf '%65536s\0\n' 'codex-cli 1.0.0'
    exit 0
fi
if [[ -f $0.slow ]]; then sleep 30; fi
if [[ -f $0.state ]]; then read -r version <"$0.state"; fi
if [[ $1 == update ]]; then
    echo update >>"$0.calls"
    if [[ -f $0.progress ]]; then
        for ((i = 0; i < 1000; i++)); do printf '%79s\r' "Progress $i"; done
        printf 'Checking...\rE:0\rResolved version: 1.2.0\n'
        echo 1.1.0 >"$0.state"
        exit 0
    fi
    if [[ -f $0.suffix ]]; then
        printf '\r%65536s-beta.1\n' 'Resolved version: 1.2.0'
        echo 1.2.0 >"$0.state"
        exit 0
    fi
    if [[ -f $0.oversize ]]; then
        printf '%131072s' x
        sleep 30
        exit 1
    fi
    if flock -n "$HOME" true; then echo 'The lock was free.'; exit 90; fi
    if [[ -f $0.fail ]]; then printf '\033[31mDownload\177\302\204 failed.\033[0m\n' >&2; exit 7; fi
    echo 'Connecting to 10.0.0.1'
    [[ -f $0.keep ]] && exit 0
    if [[ $0 == */codex ]]; then echo '==> Updating Codex CLI from 1.0.0 to 1.0.1'; fi
    if [[ $0 == */codex ]]; then echo '==> Resolved version: 1.0.1' >&2
    else echo 'Updating from 1.0.0 to 1.0.1'; fi
    echo 1.0.1 >"$0.state"
elif [[ $0 == */codex ]]; then echo "codex-cli $version"
else echo "$version (Claude Code)"; fi
'@
            Set-Content -LiteralPath $file -Value $script.Replace("`r",'')
            chmod +x $file
        }
    }
}

Describe 'Client commands with Windows transport fixtures' -Skip:(!$IsWindows) {
    BeforeAll {
        $script:root = Split-Path $PSScriptRoot
        $script:fixture = Join-Path $TestDrive 'transport.exe'
        rustc --edition 2024 "$PSScriptRoot/ClientTransport.rs" -o $fixture
        if ($LASTEXITCODE) { throw 'Could not compile the transport fixture.' }
    }

    BeforeEach {
        $script:systemRoot = $env:SystemRoot
        $script:fakeRoot = Join-Path $TestDrive ([guid]::NewGuid().ToString())
        $script:ssh = "$fakeRoot/System32/OpenSSH"
        $script:wsl = "$fakeRoot/System32"
        $null = New-Item -ItemType Directory -Path $ssh -Force
        Copy-Item -LiteralPath $fixture -Destination "$ssh/ssh.exe"
        Copy-Item -LiteralPath $fixture -Destination "$wsl/wsl.exe"
        $script:config = "$fakeRoot/targets.json"
        '[{"Name":"Remote","Kind":"SSH","Host":"fixture.invalid","Aliases":["R"]},{"Name":"Linux","Kind":"WSL","User":"tester"}]' |
            Set-Content -LiteralPath $config
        $env:SystemRoot = $fakeRoot
    }

    AfterEach { $env:SystemRoot = $systemRoot }

    It 'reads both targets in configuration order and keeps previews read-only' {
        Set-Content -LiteralPath "$ssh/mode","$wsl/mode" -NoNewline -Value parallel
        $rows = & "$root/ai-version.ps1" -ConfigPath $config -Target Linux,R,Remote -ThrottleLimit 2 -PassThru
        $LASTEXITCODE | Should -Be 0
        $rows.Target -join ',' | Should -Be 'Remote,Remote,Linux,Linux'
        $rows.Version -join ',' | Should -Be '2.0.0,1.0.0,2.0.0,1.0.0'
        Set-Content -LiteralPath "$ssh/mode","$wsl/mode" -NoNewline -Value sequential
        $rows = & "$root/ai-update.ps1" -ConfigPath $config -Sequential -WhatIf -PassThru
        $LASTEXITCODE | Should -Be 0
        $rows.Status -join ',' | Should -Be 'Skipped,Skipped,Skipped,Skipped'
        foreach ($dir in $ssh,$wsl) {
            (Get-Content -LiteralPath "$dir/requests") -join ',' |
                Should -Be 'connect,claude version,codex version,connect,claude version,codex version'
        }
    }

    It 'handles the SSH fixture case <mode>' -ForEach @(
        @{ mode='noisy'; status='Updated'; code=0; calls='connect,codex version,codex update,codex version' }
        @{ mode='long-error'; status='Failed'; code=1; calls='connect,codex version' }
        @{ mode='oversize'; status='Failed'; code=1; calls='connect,codex version' }
        @{ mode='oversize-write'; status='Unverified'; code=1; calls='connect,codex version,codex update,connect,codex version' }
        @{ mode='prerelease'; status='Unverified'; code=1; calls='connect,codex version,codex update,codex version' }
        @{ mode='denied'; status='Failed'; code=1; calls='connect,codex version' }
        @{ mode='retry'; status='Updated'; code=0; calls='connect,codex version,connect,codex version,codex update,codex version' }
        @{ mode='drop'; status='Updated'; code=0; calls='connect,codex version,codex update,connect,codex version' }
        @{ mode='slow'; status='Unverified'; code=1; calls='connect,codex version,codex update,connect,codex version' }
        @{ mode='mismatch'; status='Unverified'; code=1; calls='connect,codex version,codex update,codex version' }
        @{ mode='bad'; status='Failed'; code=1; calls='connect,codex version' }
    ) {
        Set-Content -LiteralPath "$ssh/mode" -NoNewline -Value $mode
        $row = & "$root/ai-update.ps1" -ConfigPath $config -Target R -Tool codex -TimeoutSeconds 2 -PassThru
        $LASTEXITCODE | Should -Be $code
        $row.Status | Should -Be $status
        if ($mode -eq 'long-error') { $row.Message.Length | Should -Be 1024 }
        if ($mode -eq 'oversize') { $row.Message | Should -Match 'too long' }
        if ($mode -eq 'prerelease') { $row.Message | Should -Match '1\.2\.0-beta\.1' }
        (Get-Content -LiteralPath "$ssh/requests") -join ',' | Should -Be $calls
    }

    It 'does not treat an SSH diagnostic as permission to install Codex' {
        Set-Content -LiteralPath "$ssh/mode" -NoNewline -Value transport-missing
        $row = & "$root/Setup-AiCli.ps1" -ConfigPath $config -Target R -PassThru
        $LASTEXITCODE | Should -Be 1
        $row.Status | Should -Be 'Failed'
        (Get-Content -LiteralPath "$ssh/requests") -join ',' | Should -Be 'connect,codex version'
    }

    It 'checks a missing Codex install once on WSL after a lost reply' {
        Set-Content -LiteralPath "$wsl/mode" -NoNewline -Value install
        $row = & "$root/Setup-AiCli.ps1" -ConfigPath $config -Target Linux -PassThru
        $LASTEXITCODE | Should -Be 0
        $row.Status | Should -Be 'Installed'
        $row.Version | Should -Be '1.1.0'
        (Get-Content -LiteralPath "$wsl/requests") -join ',' |
            Should -Be 'connect,codex version,codex install,connect,codex version'
    }
}

Describe 'Client execution' {
    BeforeEach {
        $testRoot = Join-Path $TestDrive "native clients $([guid]::NewGuid())"
        $bin = Join-Path $testRoot '.local/bin'
        $null = New-Item -ItemType Directory -Force -Path $bin
        $script:site = [pscustomobject]@{ Name='Test'; Kind='Local'; BinDirectory=$bin }
        if (!$IsWindows) {
            $script:previousHome = $env:HOME
            $script:previousPath = $env:PATH
            $env:HOME = $testRoot
            $env:PATH = "$($testRoot):/usr/bin:/bin"
        }
    }

    AfterEach {
        if (!$IsWindows) {
            $env:PATH = $previousPath
            $env:HOME = $previousHome
        }
    }

    It 'uses the native exit code even if a background process outlives the client' -Skip:(!$IsWindows) {
        New-TestClient codex
        Set-Content "$bin/codex.background" 'background'
        Set-Content "$bin/codex.fail" 'fail'
        try {
            $rows = @(& $worker -Site $site -Tool codex -Action Update -TimeoutSeconds 4)
            $rows[-1].Status | Should -Be Failed
            $rows[-1].Message | Should -Match 'code 7'
            Get-Process -Id (Get-Content "$bin/codex.pid") | Should -Not -BeNullOrEmpty
        } finally {
            if (Test-Path "$bin/codex.pid") {
                Stop-Process -Id (Get-Content "$bin/codex.pid") -ErrorAction SilentlyContinue
            }
        }
    }

    It 'excludes the trailing ellipsis from a Claude prerelease hint' -Skip:(!$IsWindows) {
        New-TestClient claude
        Set-Content "$bin/claude.beta" 'beta'
        $rows = @(& $worker -Site $site -Tool claude -Action Update)
        $rows[-1].Status | Should -Be Updated
        $rows[-1].Version | Should -Be '1.0.1-beta.1'
    }

    It 'rejects an oversized version hint even across a Bash read boundary' -Skip:$IsWindows {
        New-TestClient codex
        Set-Content "$bin/codex.suffix" 'suffix'
        $rows = @(& $worker -Site $site -Tool codex -Action Update)
        $rows[-1].Status | Should -Be 'Unverified'
        $rows[-1].Message | Should -Match 'too long'
        @(Get-Content "$bin/codex.calls").Count | Should -Be 1
    }

    It 'fails if the executable disappears after the version check' -Skip:(!$IsWindows) {
        New-TestClient codex
        Set-Content "$bin/codex.disappear" 'disappear'
        $rows = @(& $worker -Site $site -Tool codex -Action Update)
        $rows.Status -join ',' | Should -Be 'Checking,Updating,Failed'
        "$bin/codex.calls" | Should -Not -Exist
    }

    It 'keeps a version hint after Bash progress and treats embedded status text as data' -Skip:$IsWindows {
        New-TestClient codex
        Set-Content "$bin/codex.progress" 'progress'
        $rows = @(& $worker -Site $site -Tool codex -Action Update)
        $rows[-1].Status | Should -Be 'Unverified'
        $rows[-1].Message | Should -Be 'Expected 1.2.0. Found 1.1.0.'
        @(Get-Content "$bin/codex.calls").Count | Should -Be 1
    }

    It 'reports a failed launch before a native update starts' -Skip:(!$IsWindows) {
        New-TestClient codex
        Set-Content "$bin/codex.broken" 'replace'
        $rows = @(& $worker -Site $site -Tool codex -Action Update)
        $rows.Status -join ',' | Should -Be 'Checking,Updating,Failed'
        $rows[-1].Message | Should -Not -BeNullOrEmpty
        "$bin/codex.calls" | Should -Not -Exist
    }

    It 'reads a native version after carriage return progress' -Skip:(!$IsWindows) {
        New-TestClient codex
        Set-Content "$bin/codex.progress" 'progress'
        $rows = @(& $worker -Site $site -Tool codex)
        $rows[-1].Version | Should -Be '1.2.3-beta.1+build'
    }

    It 'rejects a second Windows writer while allowing a reader' -Skip:(!$IsWindows) {
        New-TestClient codex
        $name = 'Local\Vtilities.ClientUpdate.' + [StringComparer]::OrdinalIgnoreCase.GetHashCode($bin)
        $mutex = [Threading.Mutex]::new($true, $name)
        try {
            $job = Start-ThreadJob {
                & $using:worker -Site $using:site -Tool codex -Action Update
                & $using:worker -Site $using:site -Tool codex -Action Version
            }
            $rows = @(Receive-Job -Job $job -Wait -AutoRemoveJob)
            $rows.Status -join ',' | Should -Be 'Failed,Checking,OK'
            "$bin/codex.calls" | Should -Not -Exist
        } finally {
            $mutex.ReleaseMutex()
            $mutex.Dispose()
        }
    }

    It 'supplies the Windows installer with the OS in a restricted environment' -Skip:(!$IsWindows) {
        New-TestClient codex
        $previousOS = $env:OS
        try {
            $env:OS = $null
            $events = @(& $worker -Site $site -Tool codex -Action Update)
            $events[-1].Status | Should -Be 'Updated'
            $env:OS | Should -BeNullOrEmpty
        } finally { $env:OS = $previousOS }
    }

    It 'reports both target versions during updates and verifies both installed versions' {
        New-TestClient claude
        New-TestClient codex
        $events = @(& $worker -Site $site -Action Update)
        foreach ($client in 'claude','codex') {
            $rows = @($events | Where-Object Tool -EQ $client)
            $rows[-1].Status | Should -Be 'Updated'
            $rows[-1].Version | Should -Be '1.0.1'
            $rows[-1].Before | Should -Be '1.0.0'
            $candidate = @($rows | Where-Object { $_.Status -eq 'Updating' -and $_.Version -eq '1.0.1' })
            $candidate.Count | Should -Be 1
            @($rows | Where-Object Version -Like '10.*').Count | Should -Be 0
            @(Get-Content "$bin/$client.calls").Count | Should -Be 1
        }
        if (!$IsWindows) {
            flock -n $testRoot true
            $LASTEXITCODE | Should -Be 0
        }
    }

    It 'keeps the other client result after a nonzero exit and detects no change' {
        New-TestClient claude
        New-TestClient codex
        Set-Content "$bin/claude.fail" 'fail'
        Set-Content "$bin/codex.state" '1.0.1'
        $events = @(& $worker -Site $site -Action Update)
        ($events | Where-Object Status -EQ Failed).Message | Should -Be 'The update command exited with code 7. Download failed.'
        $events[-1].Status | Should -Be 'Unchanged'
    }

    It 'times out an unresponsive version command without starting an update' {
        New-TestClient codex
        Set-Content "$bin/codex.slow" 'slow'
        $events = @(& $worker -Site $site -Tool codex -Action Update -TimeoutSeconds 1)
        $events[-1].Status | Should -Be 'Failed'
        $events[-1].Message | Should -Match 'timed out'
        "$bin/codex.calls" | Should -Not -Exist
    }

    It 'accepts 64 KiB of text after Bash drops a NUL byte' -Skip:$IsWindows {
        New-TestClient codex
        Set-Content "$bin/codex.boundary" 'boundary'
        $events = @(& $worker -Site $site -Tool codex)
        $events[-1].Status | Should -Be 'OK'
        $events[-1].Version | Should -Be '1.0.0'
    }

    It 'rejects a long Bash line before the client closes it' -Skip:$IsWindows {
        New-TestClient codex
        Set-Content "$bin/codex.oversize" 'oversize'
        $events = @(& $worker -Site $site -Tool codex -Action Update -TimeoutSeconds 5)
        $events[-1].Status | Should -Be 'Unverified'
        $events[-1].Message | Should -Match 'too long'
        @(Get-Content "$bin/codex.calls").Count | Should -Be 1
    }

    It 'does not download an absent client or overwrite a second native copy' -Skip:$IsWindows {
        Set-Content "$testRoot/curl" "#!/bin/sh`ntouch '$testRoot/downloaded'`nexit 1"
        chmod +x "$testRoot/curl"
        $events = @(& $worker -Site $site -Action Update -Tool codex)
        $events[-1].Status | Should -Be 'Missing'
        Set-Content "$testRoot/codex" "#!/bin/sh`nexit 1"
        chmod +x "$testRoot/codex"
        $events = @(& $worker -Site $site -Action Update -Tool codex -InstallMissingCodex)
        $events[-1].Status | Should -Be 'Failed'
        $events[-1].Message | Should -Match 'Another copy exists on PATH'
        "$testRoot/downloaded" | Should -Not -Exist
    }

    It 'does not update a client during a read or a request to install missing clients' {
        New-TestClient codex
        foreach ($action in 'Version','Install') {
            $events = @(& $worker -Site $site -Action $action -Tool codex -InstallMissingCodex)
            $events[-1].Status | Should -Be 'OK'
        }
        "$bin/codex.calls" | Should -Not -Exist
    }

    It 'refuses SSH options in the host field' {
        $unsafe = [pscustomobject]@{ Name='Invalid'; Kind='SSH'; Host='-V' }
        $events = @(& $worker -Site $unsafe -Action Update -Tool claude)
        $events[-1].Status | Should -Be 'Failed'
        $events[-1].Message | Should -Match 'Invalid SSH alias'
    }

    It 'rejects a user who bypasses the remote account check' {
        $unsafe = [pscustomobject]@{ Name='Invalid'; Kind='SSH'; Host='test.invalid'; User='-' }
        $events = @(& $worker -Site $unsafe -Action Version -Tool claude)
        $events[-1].Status | Should -Be 'Failed'
        $events[-1].Message | Should -Match 'Invalid user name'
    }

    Context 'SSH transport' -Skip:$IsWindows {
        BeforeEach {
            $ssh = @'
#!/usr/bin/env bash
cd "$HOME" || exit 1
echo connect >>connections
if [[ -f drop ]]; then
    rm drop
    # Forward the first reply. Drop the second after the client exits.
    for i in 1 2; do IFS= read -r request && echo "$request"; done | tee -a requests | sh -c "${!#}" |
        while IFS= read -r line; do
            [[ $line == E:* && -n $second ]] && exit 255
            echo "$line"
            [[ $line == E:* ]] && second=yes
        done
else
    tee -a requests | sh -c "${!#}"
fi
'@
            Set-Content "$testRoot/ssh" $ssh.Replace("`r",'')
            chmod +x "$testRoot/ssh"
            $script:server = [pscustomobject]@{ Name='Test'; Kind='SSH'; Host='test.invalid'; User=(id -un) }
            New-TestClient codex
        }

        It 'uses the same connection after a client error' {
            New-TestClient claude
            Set-Content "$bin/claude.fail" 'fail'
            $events = @(& $worker -Site $server -Action Update -TimeoutSeconds 5)
            ($events | Where-Object Status -EQ Failed).Tool | Should -Be 'claude'
            $events[-1].Status | Should -Be 'Updated'
            @(Get-Content "$testRoot/connections").Count | Should -Be 1
        }

        It 'reports <outcome> after a lost reply without a second write' -ForEach @(
            @{ outcome = 'Updated' }
            @{ outcome = 'Unverified' }
        ) {
            Set-Content "$testRoot/drop" 'drop'
            if ($outcome -eq 'Unverified') { Set-Content "$bin/codex.keep" 'keep' }
            $events = @(& $worker -Site $server -Action Update -Tool codex -TimeoutSeconds 5)
            $events[-1].Status | Should -Be $outcome
            @(Get-Content "$bin/codex.calls").Count | Should -Be 1
            @(Get-Content "$testRoot/connections").Count | Should -Be 2
            (Get-Content "$testRoot/requests") -join ',' | Should -Be 'codex version,codex update,codex version'
        }
    }
}
