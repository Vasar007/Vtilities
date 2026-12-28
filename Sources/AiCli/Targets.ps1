function Get-ClientTarget {
    param([string]$Path, [string[]]$Selection)
    $sites = @()

    if (!$Path) {
        $Path = Join-Path $HOME '.vtilities/Targets.json'
        if (!(Test-Path -LiteralPath $Path)) {
            $sites = @(@{Name='PC'; Kind='Local'})
        }
    }
    if (!$sites) {
        $sites = @(Get-Content -Raw -LiteralPath $Path | ConvertFrom-Json -AsHashtable)
    }
    if (!$sites.Count) { throw 'The target list is empty.' }
    $lookup = @{}
    $endpoints = @{}
    foreach ($site in $sites) {
        if ($site -isnot [Collections.IDictionary] -or $site['Kind'] -notin 'Local','WSL','SSH') {
            throw 'Expected Local, WSL or SSH.'
        }
        if ($site.Kind -eq 'WSL' -and !$IsWindows) { throw 'Only Windows supports WSL targets.' }
        if ($site.Kind -eq 'SSH' -and ($site['Host'] -isnot [string] -or $site.Host -notmatch '\A[a-z0-9_][a-z0-9._-]*\z')) {
            throw 'An SSH target needs a valid host alias.'
        }
        if ($null -ne $site['User'] -and ($site.User -isnot [string] -or
            ($site.User -and $site.User -cnotmatch '\A[a-z_][a-z0-9_-]*\z'))) {
            throw 'Invalid user name.'
        }
        $endpoint = if ($site.Kind -eq 'SSH') { "SSH/$($site.Host)" } else { $site.Kind }
        if ($endpoints[$endpoint]) { throw "Duplicate destination $endpoint." }
        $endpoints[$endpoint] = $true
        foreach ($name in @($site['Name']) + @($site['Aliases'] | Where-Object { $_ })) {
            if ($name -isnot [string] -or $name -notmatch '\A[a-z0-9_][a-z0-9_.-]{0,62}\z' -or $lookup[$name]) {
                throw 'Each target name and alias must be valid and unique.'
            }
            $lookup[$name] = $site.Name
        }
    }
    $wanted = foreach ($name in $Selection) {
        if (!$lookup[$name]) { throw "Unknown target '$name'. See $Path." }
        $lookup[$name]
    }
    foreach ($site in $sites) {
        if (!$Selection -or $site.Name -in $wanted) {
            [pscustomobject]@{Name=$site.Name; Kind=$site.Kind; Host=$site['Host']; User=$site['User']}
        }
    }
}
