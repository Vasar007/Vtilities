BeforeAll {
    $root = Split-Path $PSScriptRoot
    . "$root/Sources/AiCli/Display.ps1"
    . "$root/Sources/AiCli/Targets.ps1"
}

Describe 'Client output' {
    It 'shows both candidate versions, all states and one progress bar' {
        $rows = [ordered]@{
            'PC/claude' = @{Status='Updating'; Before='1.0.0'; Version='1.1.0'}
            'PC/codex' = @{Status='Updating'; Before='2.1.3'; Version='2.2.0'}
        }
        $percent = Get-ProgressValue $rows.Values
        $percent | Should -BeGreaterThan 0
        $percent | Should -BeLessThan 100
        foreach ($width in 52,100) {
            $lines = @(Get-ClientFrame $rows @([pscustomobject]@{Name='PC'}) @('claude','codex') $width $true $false $percent)
            $text = $lines -join "`n"
            $text | Should -Match 'Claude Code'
            $text | Should -Match 'Codex'
            $text | Should -Match '1\.0\.0 -> 1\.1\.0 Updating'
            $text | Should -Match '2\.1\.3 -> 2\.2\.0 Updating'
            $lines[-1] | Should -Match '^\[#+-+\] \d+%$'
            $text | Should -Not -Match '[^\x00-\x7F]'
        }
        $rows['PC/claude'].Status = 'Unverified'
        $rows['PC/codex'].Status = 'Updated'
        Get-ProgressValue $rows.Values | Should -Be 100
    }

    It 'does not invent a target version' {
        Format-ClientCell @{Status='Updating'; Before='2.0.1'} $false | Should -Match '2.0.1 → \? ↻ Updating'
    }

    It 'keeps live rows within the terminal and preserves the full final result' {
        $name = 'a' * 63
        $version = '1.0.0-' + 'b' * 100
        $rows = @{ "$name/codex" = @{Status='Updating'; Before='1.0.0'; Version=$version} }
        $options = @{ Rows=$rows; Sites=@([pscustomobject]@{Name=$name}); Clients=@('codex'); Width=60 }
        $frame = @(Get-ClientFrame @options -Live)
        $frame | ForEach-Object { $_.Length | Should -BeLessOrEqual 60 }
        $frame[1] | Should -Match 'Updating$'
        (Get-ClientFrame @options) -join ' ' | Should -Match ([regex]::Escape($version))
    }
}

Describe 'Command routing' {
    BeforeEach {
        $folder = Join-Path $TestDrive ([guid]::NewGuid().ToString())
        $null = New-Item -ItemType Directory -Path "$folder/Sources/AiCli" -Force
        foreach ($file in 'ai-version','ai-update','Update-ClaudeCode','Setup-AiCli') {
            Copy-Item "$root/$file.ps1" $folder
        }
        foreach ($file in 'Run','Display','Targets') {
            Copy-Item "$root/Sources/AiCli/$file.ps1" "$folder/Sources/AiCli"
        }
        @'
param($Site,$Tool,$Action,$InstallMissingCodex,$TimeoutSeconds)
if ($Site.Name -eq 'Broken') { throw 'No session' }
foreach ($client in $Tool) {
    if ($client -eq 'codex' -and $Site.Name -in 'ReadCrash','WriteCrash','EarlyExit') {
        $stages = if ($Site.Name -eq 'ReadCrash') { 'Checking','Retrying' } else { 'Updating','Verifying','Retrying' }
        foreach ($stage in $stages) {
            [pscustomobject]@{
                Target=$Site.Name; Tool=$client; Before='1.0.0'; Version='1.1.0'; Status=$stage
                Message=''; Detail=''
            }
        }
        if ($Site.Name -eq 'EarlyExit') { return }
        throw 'Lost worker'
    }
    $status = if ($Action -eq 'Version') { 'OK' } else { 'Updated' }
    if ($Site.Name -eq 'Empty') { $status = 'Missing' }
    [pscustomobject]@{
        Target=$Site.Name; Tool=$client; Before='1.0.0'; Version='1.0.0'; Status=$status
        Message="$Action/$InstallMissingCodex/$TimeoutSeconds"; Detail=''
    }
}
'@ | Set-Content -LiteralPath "$folder/Sources/AiCli/Worker.ps1"
        $config = "$folder/fixture.json"
        '[{"Name":"PC","Kind":"Local"},{"Name":"Broken","Kind":"SSH","Host":"test.invalid","Aliases":["Remote"]}]' |
            Set-Content -LiteralPath $config
    }

    It 'preserves good results and returns a failure for the broken host' {
        $result = @(& "$folder/ai-version.ps1" -ConfigPath $config -PassThru)
        $LASTEXITCODE | Should -Be 1
        $result.Count | Should -Be 4
        $result.Status -join ',' | Should -Be 'OK,OK,Failed,Failed'
    }

    It 'keeps completed results and clears the candidate after a worker crash' {
        '[{"Name":"ReadCrash","Kind":"Local"},{"Name":"WriteCrash","Kind":"SSH","Host":"test.invalid"}]' |
            Set-Content -LiteralPath $config
        $result = & "$folder/ai-update.ps1" -ConfigPath $config -PassThru
        $LASTEXITCODE | Should -Be 1
        $result.Status -join ',' | Should -Be 'Updated,Failed,Updated,Unverified'
        $result[1].Version | Should -BeNullOrEmpty
        $result[3].Version | Should -BeNullOrEmpty
        $result[3].Message | Should -Not -Match 'System.Management.Automation'
    }

    It 'keeps results in strict mode when a worker ends without an exception' {
        Set-StrictMode -Version Latest
        '[{"Name":"EarlyExit","Kind":"Local"}]' | Set-Content -LiteralPath $config
        $result = & "$folder/ai-update.ps1" -ConfigPath $config -PassThru
        $LASTEXITCODE | Should -Be 1
        $result.Status -join ',' | Should -Be 'Updated,Unverified'
        $result[1].Version | Should -BeNullOrEmpty
    }

    It 'keeps previews read-only even with the missing client switch' {
        $result = & "$folder/ai-update.ps1" -Target PC -ConfigPath $config -InstallMissingCodex -WhatIf -PassThru
        $LASTEXITCODE | Should -Be 0
        $result.Status -join ',' | Should -Be 'Skipped,Skipped'
        $result[0].Message | Should -Be 'Version/False/600'
    }

    It 'preserves the single client default and deduplicates aliases' {
        $result = & "$folder/Update-ClaudeCode.ps1" -Target PC -ConfigPath $config -PassThru
        $result.Tool | Should -Be 'claude'
        $result.Message | Should -Be 'Update/False/600'
        @(Get-ClientTarget $config @('Remote','Broken')).Count | Should -Be 1
        { Get-ClientTarget $config @('Other') } | Should -Throw '*Unknown target*'
    }

    It 'does not expand empty selections to every machine' {
        { & "$folder/ai-update.ps1" -Target @() -ConfigPath $config -PassThru -ErrorAction Stop } | Should -Throw
        { & "$folder/ai-update.ps1" -Target $null -ConfigPath $config -PassThru -ErrorAction Stop } | Should -Throw
        Set-StrictMode -Version Latest
        @(Get-ClientTarget $config).Count | Should -Be 2
    }

    It 'can preview an absent Codex install without changing the host' {
        '[{"Name":"Empty","Kind":"SSH","Host":"test.invalid"}]' | Set-Content $config
        $result = & "$folder/Setup-AiCli.ps1" -ConfigPath $config -WhatIf -PassThru
        $LASTEXITCODE | Should -Be 0
        $result.Status | Should -Be 'Skipped'
        $result.Message | Should -Be 'Version/False/600'
    }

    It 'rejects duplicate hosts and option-like SSH aliases before launching jobs' {
        '[{"Name":"A","Kind":"SSH","Host":"demo"},{"Name":"B","Kind":"SSH","Host":"demo"}]' | Set-Content $config
        { Get-ClientTarget $config } | Should -Throw '*Duplicate destination*'
        '[{"Name":"A","Kind":"SSH","Host":"-V"}]' | Set-Content $config
        { Get-ClientTarget $config } | Should -Throw '*host alias*'
        foreach ($userValue in '["tester"]','[]','[""]','[null]','false','0') {
            ('[{"Name":"A","Kind":"SSH","Host":"demo","User":' + $userValue + '}]') | Set-Content $config
            { Get-ClientTarget $config } | Should -Throw '*user name*'
        }
    }
}
