BeforeAll {
    function Get-ParameterSignature {
        param([string] $Path, [string[]] $Omit)

        $errors = $null
        $tree = [Management.Automation.Language.Parser]::ParseFile($Path, [ref] $null, [ref] $errors)
        if ($errors.Count -or !$tree.ParamBlock) { throw "Cannot read parameters in $Path. $errors" }
        foreach ($parameter in $tree.ParamBlock.Parameters) {
            $name = $parameter.Name.VariablePath.UserPath
            if ($name -in $Omit) { continue }
            $rules = foreach ($attribute in $parameter.Attributes) {
                $kind = $attribute.TypeName.Name
                if ($kind -notin 'ValidateSet', 'ValidateRange') { continue }
                if ($attribute.NamedArguments.Count) { throw "Review named arguments of $kind on $name in $Path." }
                $values = @($attribute.PositionalArguments | ForEach-Object { $_.SafeGetValue() })
                if ($kind -eq 'ValidateSet') { $values = @($values | Sort-Object) }
                "$kind$(ConvertTo-Json -Compress -InputObject $values)"
            }
            "$name $($parameter.StaticType.FullName) $($rules -join ' ')"
        }
    }
}

Describe 'Client command parameters' {
    It '<Command> exposes its subset of the runner parameters' -ForEach @(
        @{ Command = 'ai-update.ps1'; Omit = @('Action') }
        @{ Command = 'ai-version.ps1'; Omit = @('Action', 'InstallMissingCodex') }
        @{ Command = 'Update-ClaudeCode.ps1'; Omit = @() }
        @{
            Command = 'Setup-AiCli.ps1'
            Omit = @('Action', 'Tool', 'InstallMissingCodex', 'Sequential', 'ThrottleLimit', 'TimeoutSeconds')
        }
    ) {
        $root = Split-Path -Parent $PSScriptRoot
        $expected = Get-ParameterSignature "$root/Sources/AiCli/Run.ps1" -Omit $Omit
        $actual = Get-ParameterSignature "$root/$Command"
        Compare-Object $expected $actual | Should -BeNullOrEmpty
    }
}
