BeforeAll {
    & "$PSScriptRoot/../Build-AiCli.ps1"
    $script:cli = Join-Path $PSScriptRoot '../.local/AiCli/release/vtil-ai'
    if ($IsWindows) { $script:cli += '.exe' }
    if (!(Test-Path -LiteralPath $cli -PathType Leaf)) { throw "Missing CLI: $cli" }

    function Start-TestCli {
        param([string[]]$Arguments)

        $info = [Diagnostics.ProcessStartInfo]::new($cli)
        $info.UseShellExecute = $false
        $info.CreateNoWindow = $true
        $info.WorkingDirectory = $testRoot
        $info.RedirectStandardInput = $info.RedirectStandardOutput = $info.RedirectStandardError = $true
        $info.StandardOutputEncoding = $info.StandardErrorEncoding = [Text.UTF8Encoding]::new($false)
        $info.Environment.Clear()
        $info.Environment['HOME'] = $testRoot
        $info.Environment['PATH'] = $testRoot
        if ($IsWindows) {
            $info.Environment['USERPROFILE'] = $testRoot
            $info.Environment['LOCALAPPDATA'] = $testRoot
            $info.Environment['SystemRoot'] = $testRoot
        } else {
            $info.Environment['PATH'] = "$($testRoot):/usr/bin:/bin"
        }
        foreach ($argument in $Arguments) { $info.ArgumentList.Add($argument) }
        $process = [Diagnostics.Process]::Start($info)
        $process.StandardInput.Close()
        [pscustomobject]@{
            Process = $process
            Out = $process.StandardOutput.ReadToEndAsync()
            Err = $process.StandardError.ReadToEndAsync()
        }
    }

    function Receive-TestCli {
        param($Run, [int]$ExitCode = 0)
        $process = $Run.Process
        try {
            if (!$process.WaitForExit(30000)) {
                $process.Kill($true)
                $process.WaitForExit()
                throw 'CLI did not exit within 30 seconds.'
            }
            if (!$Run.Out.Wait(5000) -or !$Run.Err.Wait(5000)) {
                throw 'A descendant kept the CLI output pipes open after the command exited.'
            }
            $output = $Run.Out.GetAwaiter().GetResult()
            $diagnostics = $Run.Err.GetAwaiter().GetResult()
            if ($process.ExitCode -ne $ExitCode) {
                throw "Expected exit $ExitCode, got $($process.ExitCode). $diagnostics $output"
            }
            return $output
        } finally {
            $process.Dispose()
        }
    }

    function Invoke-TestCli {
        param([string[]]$Arguments, [int]$ExitCode = 0)
        $output = Receive-TestCli (Start-TestCli ($Arguments + '--json')) $ExitCode
        $output.TrimStart() | Should -Match '^\['
        $output | ConvertFrom-Json
    }

    function New-TestClient {
        param([string]$Name)
        if ($IsWindows) {
            $dir = if ($Name -eq 'codex') { "$testRoot/Programs/OpenAI/Codex/bin" } else { $bin }
            $null = New-Item -ItemType Directory -Force -Path $dir
            Copy-Item -LiteralPath $fixture -Destination "$dir/$Name.exe"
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

Describe 'Standalone client commands' {
    BeforeAll {
        if ($IsWindows) {
            $script:fixture = Join-Path $TestDrive 'transport.exe'
            rustc --edition 2024 -C target-feature=+crt-static "$PSScriptRoot/ClientTransport.rs" -o $fixture
            if ($LASTEXITCODE) { throw 'Could not compile the fixture.' }
        }
    }

    BeforeEach {
        $script:testRoot = Join-Path $TestDrive "native clients $([guid]::NewGuid())"
        $script:bin = Join-Path $testRoot '.local/bin'
        $null = New-Item -ItemType Directory -Force -Path $bin
        $script:config = "$testRoot/targets.json"
        if ($IsWindows) {
            $script:ssh = "$testRoot/System32/OpenSSH"
            $script:wsl = "$testRoot/System32"
            $null = New-Item -ItemType Directory -Path $ssh -Force
            Copy-Item -LiteralPath $fixture -Destination "$ssh/ssh.exe"
            Copy-Item -LiteralPath $fixture -Destination "$wsl/wsl.exe"
            '[{"Name":"Remote","Kind":"SSH","Host":"fixture.invalid","Aliases":["R"]},{"Name":"Linux","Kind":"WSL","User":"tester"}]' |
                Set-Content -LiteralPath $config
        } else {
            foreach ($tool in 'ssh','curl') {
                Set-Content -LiteralPath "$testRoot/$tool" -Value "#!/bin/sh`ntouch '$testRoot/unexpected-$tool'`nexit 1"
                chmod +x "$testRoot/$tool"
            }
        }
    }

    AfterEach {
        "$testRoot/unexpected-ssh" | Should -Not -Exist
        "$testRoot/unexpected-curl" | Should -Not -Exist
    }

    Context 'Windows transports' -Skip:(!$IsWindows) {
        It 'runs targets in parallel, keeps their order and makes dry runs read-only' {
            Set-Content -LiteralPath "$ssh/mode","$wsl/mode" -NoNewline -Value parallel
            $rows = Invoke-TestCli @('versions','--config',$config,'--target','Linux,R,Remote','--jobs','2')
            $rows.target -join ',' | Should -Be 'Remote,Remote,Linux,Linux'
            $rows.version -join ',' | Should -Be '2.0.0,1.0.0,2.0.0,1.0.0'
            Set-Content -LiteralPath "$ssh/mode","$wsl/mode" -NoNewline -Value sequential
            $rows = Invoke-TestCli @('update','--config',$config,'--all','--jobs','1','--dry-run')
            $rows.status -join ',' | Should -Be 'Skipped,Skipped,Skipped,Skipped'
            foreach ($dir in $ssh,$wsl) {
                (Get-Content -LiteralPath "$dir/requests") -join ',' |
                    Should -Be 'connect,claude version,codex version,connect,claude version,codex version'
            }
        }

        It 'handles the SSH fixture case <mode>' -ForEach @(
            @{ mode='noisy'; status='Updated'; code=0; calls='connect,codex version,codex update,codex version' }
            @{ mode='long-error'; status='Failed'; code=1; calls='connect,codex version' }
            @{ mode='oversize'; status='Failed'; code=1; calls='connect,codex version' }
            @{ mode='oversize-write'; status='Unverified'; code=3; calls='connect,codex version,codex update,connect,codex version' }
            @{ mode='prerelease'; status='Unverified'; code=3; calls='connect,codex version,codex update,codex version' }
            @{ mode='denied'; status='Failed'; code=1; calls='connect,codex version' }
            @{ mode='retry'; status='Updated'; code=0; calls='connect,codex version,connect,codex version,codex update,codex version' }
            @{ mode='drop'; status='Updated'; code=0; calls='connect,codex version,codex update,connect,codex version' }
            @{ mode='slow'; status='Unverified'; code=3; calls='connect,codex version,codex update,connect,codex version' }
            @{ mode='slow-hint'; status='Unverified'; code=3; calls='connect,codex version,codex update,connect,codex version' }
            @{ mode='mismatch'; status='Unverified'; code=3; calls='connect,codex version,codex update,codex version' }
            @{ mode='bad'; status='Failed'; code=1; calls='connect,codex version' }
        ) {
            Set-Content -LiteralPath "$ssh/mode" -NoNewline -Value $mode
            $row = Invoke-TestCli @('update','--config',$config,'--target','R','--tool','codex','--timeout','2','--yes') $code
            $row.status | Should -Be $status
            if ($mode -eq 'long-error') { $row.message.Length | Should -Be 1024 }
            if ($mode -like 'slow*') { $row.message | Should -Match 'timed out' }
            if ($mode -eq 'slow-hint') { $row.message | Should -Match 'Expected 1\.2\.0\. Found 1\.0\.0\.' }
            if ($mode -eq 'oversize') { $row.message | Should -Match 'too long' }
            if ($mode -eq 'prerelease') { $row.message | Should -Match '1\.2\.0-beta\.1' }
            (Get-Content -LiteralPath "$ssh/requests") -join ',' | Should -Be $calls
        }

        It 'does not treat an SSH diagnostic as permission to install Codex' {
            Set-Content -LiteralPath "$ssh/mode" -NoNewline -Value transport-missing
            $row = Invoke-TestCli @('install','codex','--config',$config,'--target','R','--yes') 1
            $row.status | Should -Be 'Failed'
            (Get-Content -LiteralPath "$ssh/requests") -join ',' | Should -Be 'connect,codex version'
        }

        It 'verifies a WSL install after a lost reply and never replays it' {
            Set-Content -LiteralPath "$wsl/mode" -NoNewline -Value install
            $options = @('install','codex','--config',$config,'--target','Linux')
            $preview = Invoke-TestCli ($options + '--dry-run')
            $preview.status | Should -Be 'Skipped'
            $row = Invoke-TestCli ($options + '--yes')
            $row.status | Should -Be 'Installed'
            $row.version | Should -Be '1.1.0'
            (Get-Content -LiteralPath "$wsl/requests") -join ',' |
                Should -Be 'connect,codex version,connect,codex version,codex install,connect,codex version'
        }
    }

    It 'shows the installed command name in the version and help examples' {
        Receive-TestCli (Start-TestCli @('--version')) | Should -Match '^vtil-ai '
        $help = Receive-TestCli (Start-TestCli @('--help'))
        foreach ($command in 'versions', 'update', 'install') {
            $help | Should -Match "(?m)^  vtil-ai $command "
        }
    }

    It 'checks both clients on the local machine with no config' {
        New-TestClient codex
        New-TestClient claude
        $result = Invoke-TestCli @('versions')
        $result.tool -join ',' | Should -Be 'claude,codex'
        $result.status -join ',' | Should -Be 'OK,OK'
        $result.version -join ',' | Should -Be '1.0.0,1.0.0'
        $plain = Receive-TestCli (Start-TestCli @('versions','--plain'))
        $plain | Should -Match 'Claude Code'
        $plain | Should -Match 'Codex'
        $plain | Should -Not -Match '\x1b'
    }

    It 'defaults to the local target even with a configured remote' {
        New-TestClient codex
        '[{"Name":"Remote","Kind":"SSH","Host":"fixture.invalid"},{"Name":"Desk","Kind":"Local"}]' |
            Set-Content -LiteralPath $config
        $row = Invoke-TestCli @('update','--config',$config,'--tool','codex','--yes')
        $row.target | Should -Be 'Desk'
        $row.status | Should -Be 'Updated'
        if ($IsWindows) { "$ssh/requests" | Should -Not -Exist }
    }

    It 'rejects invalid targets before updating a valid local machine' {
        New-TestClient codex
        foreach ($other in @(
            '{"Name":"Remote","Kind":"SSH","Host":"-V"}'
            '{"Name":"Remote","Kind":"SSH","Host":"fixture.invalid","User":"-"}'
            '{"Name":"Remote","Kind":"SSH","Host":"fixture.invalid","User":[]}'
            '{"Name":"Remote","Kind":"SSH","Host":"fixture.invalid","Aliases":["pc"]}'
            '{"Name":"Other","Kind":"Local"}'
        )) {
            ('[{"Name":"PC","Kind":"Local"},' + $other + ']') | Set-Content -LiteralPath $config
            $null = Receive-TestCli (Start-TestCli @('update','--config',$config,'--all','--yes')) 2
            "$bin/codex.calls" | Should -Not -Exist
        }
    }

    It 'refuses a noninteractive write without approval' {
        New-TestClient codex
        $null = Receive-TestCli (Start-TestCli @('update','--tool','codex')) 2
        "$bin/codex.calls" | Should -Not -Exist
    }

    It 'reports a missing client without installing it on update' {
        $row = Invoke-TestCli @('update','--tool','codex','--yes') 1
        $row.status | Should -Be 'Missing'
        $row.version | Should -BeNullOrEmpty
        "$bin/codex.calls" | Should -Not -Exist
    }

    It 'uses the native exit code even if a background process outlives the client' -Skip:(!$IsWindows) {
        New-TestClient codex
        Set-Content "$bin/codex.background" 'background'
        Set-Content "$bin/codex.fail" 'fail'
        $helper = $null
        try {
            $row = Invoke-TestCli @('update','--tool','codex','--yes','--timeout','10') 1
            $row.status | Should -Be Failed
            $row.message | Should -Match 'code 7'
            $helper = Get-Process -Id (Get-Content "$bin/codex.pid") -ErrorAction Stop
            $helper.HasExited | Should -BeFalse
        } finally {
            Set-Content "$bin/codex.release" 'done'
            if ($helper) {
                try { $helper.WaitForExit(5000) | Should -BeTrue }
                finally { $helper.Dispose() }
            }
        }
    }

    It 'excludes the trailing ellipsis from a Claude prerelease hint' -Skip:(!$IsWindows) {
        New-TestClient claude
        Set-Content "$bin/claude.beta" 'beta'
        $row = Invoke-TestCli @('update','--tool','claude','--yes')
        $row.status | Should -Be Updated
        $row.version | Should -Be '1.0.1-beta.1'
    }

    It 'rejects a bad update hint in Bash output (<mode>)' -Skip:$IsWindows -ForEach @(
        @{ mode = 'progress'; expected = 'Expected 1.2.0. Found 1.1.0.' }
        @{ mode = 'suffix'; expected = 'too long' }
        @{ mode = 'oversize'; expected = 'too long' }
    ) {
        New-TestClient codex
        Set-Content "$bin/codex.$mode" $mode
        $row = Invoke-TestCli @('update','--tool','codex','--yes','--timeout','5') 3
        $row.status | Should -Be 'Unverified'
        $row.message | Should -Match ([regex]::Escape($expected))
        @(Get-Content "$bin/codex.calls").Count | Should -Be 1
    }

    It 'fails before an update can start after a native client change (<mode>)' -Skip:(!$IsWindows) -ForEach @(
        @{ mode = 'disappear' }
        @{ mode = 'broken' }
    ) {
        New-TestClient codex
        Set-Content "$bin/codex.$mode" $mode
        $row = Invoke-TestCli @('update','--tool','codex','--yes') 1
        $row.status | Should -Be 'Failed'
        $row.before | Should -Be '1.0.0'
        $row.message | Should -Not -BeNullOrEmpty
        "$bin/codex.calls" | Should -Not -Exist
    }

    It 'reads a native version after carriage return progress' -Skip:(!$IsWindows) {
        New-TestClient codex
        Set-Content "$bin/codex.progress" 'progress'
        $row = Invoke-TestCli @('versions','--tool','codex')
        $row.version | Should -Be '1.2.3-beta.1+build'
    }

    It 'rejects a second Windows writer while allowing a reader' -Skip:(!$IsWindows) {
        New-TestClient codex
        Set-Content "$bin/codex.hold" 'hold'
        $command = @('update','--tool','codex','--yes','--timeout','15','--json')
        $first = Start-TestCli $command
        try {
            $timer = [Diagnostics.Stopwatch]::StartNew()
            while (!(Test-Path "$bin/codex.calls") -and !$first.Process.HasExited -and $timer.Elapsed.TotalSeconds -lt 10) {
                Start-Sleep -Milliseconds 20
            }
            "$bin/codex.calls" | Should -Exist
            $second = Receive-TestCli (Start-TestCli $command) 1 | ConvertFrom-Json
            $second.status | Should -Be 'Failed'
            (Invoke-TestCli @('versions','--tool','codex')).status | Should -Be 'OK'
        } finally {
            Set-Content "$bin/codex.release" 'done'
            $result = Receive-TestCli $first | ConvertFrom-Json
        }
        $result.status | Should -Be 'Updated'
        @(Get-Content "$bin/codex.calls").Count | Should -Be 1
        (Invoke-TestCli @('update','--tool','codex','--yes')).status | Should -Be 'Unchanged'
    }

    It 'updates both clients once and verifies both installed versions' {
        New-TestClient claude
        New-TestClient codex
        $rows = Invoke-TestCli @('update','--yes')
        $rows.tool -join ',' | Should -Be 'claude,codex'
        foreach ($row in $rows) {
            $row.status | Should -Be 'Updated'
            $row.version | Should -Be '1.0.1'
            $row.before | Should -Be '1.0.0'
            @(Get-Content "$bin/$($row.tool).calls").Count | Should -Be 1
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
        $rows = Invoke-TestCli @('update','--yes') 1
        $rows.status -join ',' | Should -Be 'Failed,Unchanged'
        $rows[0].message | Should -Be 'The update command exited with code 7. Download failed.'
    }

    It 'times out an unresponsive version command without starting an update' {
        New-TestClient codex
        Set-Content "$bin/codex.slow" 'slow'
        $row = Invoke-TestCli @('update','--tool','codex','--yes','--timeout','1') 1
        $row.status | Should -Be 'Failed'
        $row.message | Should -Match 'timed out'
        "$bin/codex.calls" | Should -Not -Exist
    }

    It 'accepts 64 KiB of text after Bash drops a NUL byte' -Skip:$IsWindows {
        New-TestClient codex
        Set-Content "$bin/codex.boundary" 'boundary'
        $row = Invoke-TestCli @('versions','--tool','codex')
        $row.status | Should -Be 'OK'
        $row.version | Should -Be '1.0.0'
    }

    It 'does not overwrite a second native copy' -Skip:$IsWindows {
        Set-Content "$testRoot/codex" "#!/bin/sh`nexit 1"
        chmod +x "$testRoot/codex"
        $row = Invoke-TestCli @('install','codex','--yes') 1
        $row.status | Should -Be 'Failed'
        $row.message | Should -Match 'Another copy exists on PATH'
    }

    It 'downloads only on explicit Linux install and verifies the installed client' -Skip:$IsWindows {
        $curl = @'
#!/usr/bin/env bash
set -eu
[[ ${!#} == https://chatgpt.com/codex/install.sh ]]
echo download >>"$HOME/calls"
cat <<'INSTALL'
set -eu
[ "$CODEX_INSTALL_DIR" = "$HOME/.local/bin" ]
printf '#!/bin/sh\necho codex-cli 1.0.1\n' >"$CODEX_INSTALL_DIR/codex"
chmod +x "$CODEX_INSTALL_DIR/codex"
INSTALL
'@
        Set-Content -LiteralPath "$testRoot/curl" -Value $curl.Replace("`r",'')
        chmod +x "$testRoot/curl"
        (Invoke-TestCli @('install','codex','--dry-run')).status | Should -Be 'Skipped'
        "$testRoot/calls" | Should -Not -Exist
        $row = Invoke-TestCli @('install','codex','--yes')
        $row.status | Should -Be 'Installed'
        $row.version | Should -Be '1.0.1'
        @(Get-Content "$testRoot/calls").Count | Should -Be 1
    }

    It 'leaves existing clients alone for reads, dry runs and installs' {
        New-TestClient codex
        (Invoke-TestCli @('versions','--tool','codex')).status | Should -Be 'OK'
        (Invoke-TestCli @('update','--tool','codex','--dry-run')).status | Should -Be 'Skipped'
        (Invoke-TestCli @('install','codex','--yes')).status | Should -Be 'OK'
        "$bin/codex.calls" | Should -Not -Exist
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
            $server = [pscustomobject]@{ Name='Test'; Kind='SSH'; Host='test.invalid'; User=(id -un) }
            ConvertTo-Json -InputObject @($server) | Set-Content -LiteralPath $config
            New-TestClient codex
        }

        It 'uses the same connection after a client error' {
            New-TestClient claude
            Set-Content "$bin/claude.fail" 'fail'
            $events = Invoke-TestCli @('update','--config',$config,'--target','Test','--yes','--timeout','5') 1
            ($events | Where-Object Status -EQ Failed).Tool | Should -Be 'claude'
            $events[-1].Status | Should -Be 'Updated'
            @(Get-Content "$testRoot/connections").Count | Should -Be 1
        }

        It 'reports <outcome> after a lost reply without a second write' -ForEach @(
            @{ outcome = 'Updated'; code = 0 }
            @{ outcome = 'Unverified'; code = 3 }
        ) {
            Set-Content "$testRoot/drop" 'drop'
            if ($outcome -eq 'Unverified') { Set-Content "$bin/codex.keep" 'keep' }
            $events = Invoke-TestCli @('update','--config',$config,'--all','--tool','codex','--yes','--timeout','5') $code
            $events.status | Should -Be $outcome
            @(Get-Content "$bin/codex.calls").Count | Should -Be 1
            @(Get-Content "$testRoot/connections").Count | Should -Be 2
            (Get-Content "$testRoot/requests") -join ',' | Should -Be 'codex version,codex update,codex version'
        }
    }
}
