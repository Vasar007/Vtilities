BeforeAll {
    $script:repository = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
    $script:files = @('bot.py', 'setup.py', 'merge_gate.py', 'release_gate.py', 'profile_config.py')
    function Set-TestInstallPath {
        param([string]$Path)
        [IO.File]::WriteAllText($config, (@{install_dir = $Path} | ConvertTo-Json))
    }
}

Describe 'GitHub bot entry points' {
    BeforeEach {
        $testRoot = Join-Path $TestDrive "home $([guid]::NewGuid())"
        $checkout = Join-Path $testRoot 'checkout'
        $source = Join-Path $checkout 'Sources/GitHubBot'
        $script:install = Join-Path $checkout 'Install-GitHubBot.ps1'
        $script:invoke = Join-Path $checkout 'Invoke-GitHubBot.ps1'
        $config = Join-Path $testRoot '.vtilities/GitHubBot.json'
        $script:destination = Join-Path $testRoot '.local/bin/bot'
        $null = [IO.Directory]::CreateDirectory($source)
        $null = [IO.Directory]::CreateDirectory((Split-Path -Parent $config))
        Copy-Item -LiteralPath "$repository/Install-GitHubBot.ps1", "$repository/Invoke-GitHubBot.ps1" -Destination $checkout
        Copy-Item -LiteralPath "$repository/Sources/GitHubBot/Resolve-InstallPath.ps1" -Destination $source
        foreach ($name in $files) {
            Set-Content -LiteralPath "$source/$name" -Value @'
import json, sys
from pathlib import Path
print(json.dumps([Path(__file__).name, sys.flags.isolated, sys.dont_write_bytecode, sys.argv[1:]]))
sys.exit(17 if "fail" in sys.argv else 0)
'@
        }
        Set-TestInstallPath '.local/bin/bot'
        $script:savedProfile = $env:USERPROFILE
        $script:savedHome = $env:HOME
        $env:USERPROFILE = $env:HOME = $testRoot
    }
    AfterEach {
        $env:USERPROFILE = $savedProfile
        $env:HOME = $savedHome
    }

    It 'previews without a write and copies only the listed scripts' {
        Set-Content -LiteralPath "$source/extra.py" -Value 'unexpected'
        & $install -WhatIf
        Test-Path -LiteralPath $destination | Should -BeFalse
        & $install
        $names = Get-ChildItem -LiteralPath $destination -Name
        ($names | Sort-Object) | Should -Be ($files | Sort-Object)
        Set-Content -LiteralPath "$destination/state.json" -Value 'preserve'
        & $install
        Get-Content -LiteralPath "$destination/state.json" | Should -Be 'preserve'
    }

    It 'rejects a partial install when the last input is missing or the last target differs' {
        Remove-Item -LiteralPath "$source/profile_config.py"
        { & $install } | Should -Throw
        Test-Path -LiteralPath $destination | Should -BeFalse
        $null = [IO.Directory]::CreateDirectory($destination)
        Set-Content -LiteralPath "$source/profile_config.py" -Value 'new'
        Set-Content -LiteralPath "$destination/profile_config.py" -Value 'old'
        { & $install } | Should -Throw '*-Update*'
        Test-Path -LiteralPath "$destination/bot.py" | Should -BeFalse
        & $install -Update -WhatIf
        Get-Content -LiteralPath "$destination/profile_config.py" | Should -Be 'old'
        & $install -Update
        Get-Content -LiteralPath "$destination/profile_config.py" | Should -Be 'new'
    }

    It 'refuses a root, a path escape, a checkout or an ambiguous component' {
        foreach ($bad in '', '.', '..', '/', 'bin/../out', 'bin//out', 'bin\out', 'C:/out', '-x', 'with space', 'checkout/sub', 'trailing.') {
            Set-TestInstallPath $bad
            { & $install -WhatIf } | Should -Throw
        }
    }

    It 'refuses to install inside a second Git worktree' {
        $null = [IO.Directory]::CreateDirectory((Join-Path $testRoot 'other'))
        Set-Content -LiteralPath "$testRoot/other/.git" -Value 'gitdir: ../ignored'
        Set-TestInstallPath 'other/bot'
        { & $install } | Should -Throw '*repository*'
        Test-Path -LiteralPath "$testRoot/other/bot" | Should -BeFalse
    }

    It 'refuses missing installed code and non-text paths' {
        { & $invoke status } | Should -Throw '*Install-GitHubBot*'
        Set-Content -LiteralPath $config -Value '{"install_dir":["bot"]}'
        { & $install } | Should -Throw '*install_dir*'
        { & $invoke status } | Should -Throw '*install_dir*'
    }

    It 'refuses a linked parent for both installation and execution' {
        $outside = Join-Path $testRoot 'outside'
        $null = [IO.Directory]::CreateDirectory($outside)
        $link = Join-Path $testRoot '.local'
        $kind = if ($IsWindows) { 'Junction' } else { 'SymbolicLink' }
        $null = New-Item -Path $link -ItemType $kind -Target $outside
        { & $install -Update } | Should -Throw '*reparse point*'
        { & $invoke status } | Should -Throw '*reparse point*'
        Test-Path -LiteralPath "$outside/bin" | Should -BeFalse
    }

    It 'passes native arguments, the selected script and the exit code to the caller' {
        & $install
        $expected = @('gh', '--as', 'sample', 'issue', 'comment', '--body', 'say "hi" ; $x', '', '-Setup')
        $received = & $invoke @expected | ConvertFrom-Json
        $received[0] | Should -Be 'bot.py'
        $received[1] | Should -Be 1
        $received[2] | Should -BeTrue
        $received[3] | Should -Be $expected
        $reply = & $invoke -Setup --check fail | ConvertFrom-Json
        $LASTEXITCODE | Should -Be 17
        $reply[0] | Should -Be 'setup.py'
        $reply[3] | Should -Be @('--check', 'fail')
    }
}
