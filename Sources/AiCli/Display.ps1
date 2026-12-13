function Get-ProgressValue {
    param($Rows)
    $weights = @{Pending=0; Checking=10; Updating=45; Installing=45; Retrying=60; Verifying=85}
    $total = 0
    foreach ($row in $Rows) {
        if ($weights.ContainsKey($row.Status)) { $total += $weights[$row.Status] }
        else { $total += 100 }
    }
    [math]::Floor($total / $Rows.Count)
}

function Format-ClientCell {
    param($Row, [bool]$Ascii)
    $arrow = if ($Ascii) { '->' } else { '→' }
    $symbol = if (!$Ascii) {
        switch ($Row.Status) {
            { $_ -in 'Updated','Installed' } { '✓ ' }
            { $_ -in 'Updating','Installing','Retrying' } { '↻ ' }
            'Failed' { '✗ ' }
            { $_ -in 'Unverified','Missing' } { '! ' }
        }
    }
    $old = if ($Row.Before -and $Row.Before -ne '-') { $Row.Before } else { '?' }
    $new = if ($Row.Version -and $Row.Version -ne '-') { $Row.Version } else { '?' }
    switch ($Row.Status) {
        'Unchanged' { return "= $new" }
        'OK' { return $new }
        'Pending' { return '-' }
        'Checking' { return 'Checking' }
        'Skipped' { return "$new Skipped" }
        'Missing' { return 'Missing' }
        'Failed' { return "$old $symbol$($Row.Status)" }
        default { return "$old $arrow $new $symbol$($Row.Status)" }
    }
}

function Get-ClientFrame {
    param($Rows, $Sites, $Clients, [int]$Width, [bool]$Ascii, [bool]$Color, [int]$Percent, [switch]$Live)
    $names = @{claude='Claude Code'; codex='Codex'}
    $columns = [ordered]@{}
    $cells = @{}
    $machineWidth = [math]::Max(7, ($Sites.Name | ForEach-Object { $_.Length } | Measure-Object -Maximum).Maximum)
    foreach ($client in $Clients) {
        $size = $names[$client].Length
        foreach ($site in $Sites) {
            $key = "$($site.Name)/$client"
            $cells[$key] = Format-ClientCell $Rows[$key] $Ascii
            $size = [math]::Max($size, $cells[$key].Length)
        }
        $columns[$client] = $size
    }
    $available = $Width - $machineWidth - 2 * $Clients.Count
    # Keep columns steady while versions and states arrive.
    if (!$Ascii -and $available -ge 32 * $Clients.Count) {
        foreach ($client in $Clients) { $columns[$client] = [math]::Max(32,$columns[$client]) }
    }
    $wide = ($columns.Values | Measure-Object -Sum).Sum -le $available
    if ($wide) {
        $header = 'Machine'.PadRight($machineWidth)
        foreach ($client in $Clients) { $header += '  ' + $names[$client].PadRight($columns[$client]) }
        $header.TrimEnd()
    }
    foreach ($site in $Sites) {
        $line = $site.Name.PadRight($machineWidth)
        if (!$wide) {
            if ($Live -and $site.Name.Length -gt $Width) { $site.Name.Substring(0,$Width-1) + '…' }
            else { $site.Name }
        }
        foreach ($client in $Clients) {
            $key = "$($site.Name)/$client"
            $cell = $cells[$key].PadRight($columns[$client])
            if (!$wide -and $Live -and $cell.Length -gt $Width-14) {
                $room = [math]::Max(1,$Width - 16 - $Rows[$key].Status.Length)
                $cell = $cell.Substring(0,$room) + '… ' + $Rows[$key].Status
            }
            if ($Color) {
                $code = switch ($Rows[$key].Status) {
                    { $_ -in 'Updated','Installed' } { 32 }
                    { $_ -in 'Retrying','Unverified','Missing' } { 33 }
                    'Failed' { 31 }
                    { $_ -in 'Pending','Unchanged' } { 90 }
                    default { 36 }
                }
                $cell = "`e[${code}m$cell`e[0m"
            }
            if ($wide) { $line += "  $cell" }
            else { "  " + $names[$client].PadRight(12) + $cell.TrimEnd() }
        }
        if ($wide) { $line.TrimEnd() }
    }
    $length = [math]::Max(1, [math]::Min(54, $Width - 9))
    $filled = [int][math]::Floor($length * $Percent / 100)
    $bar = if ($Ascii) { '#' * $filled + '-' * ($length-$filled) }
           else { '█' * $filled + '░' * ($length-$filled) }
    "[$bar] $Percent%"
}
