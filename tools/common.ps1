# Shared by deploy.ps1 and pull.ps1: reads the connection settings (local\config.psd1 by default).
function Get-PiConnection([string] $ConfigFile) {
    $root = Split-Path -Parent $PSScriptRoot
    if (-not $ConfigFile) { $ConfigFile = Join-Path $root 'local\config.psd1' }
    if (-not (Test-Path -LiteralPath $ConfigFile)) {
        throw "No connection settings in $ConfigFile. Copy tools\config.example.psd1 to local\config.psd1 and fill in your Pi's address."
    }
    $cfg = Import-PowerShellDataFile -LiteralPath $ConfigFile
    foreach ($k in 'Host', 'User', 'SshKey') {
        if (-not $cfg[$k]) { throw "$ConfigFile has no $k setting." }
    }
    $key = $cfg.SshKey -replace '^~', $HOME
    if (-not (Test-Path -LiteralPath $key)) { throw "SSH key not found: $key (SshKey in $ConfigFile)." }
    [pscustomobject]@{
        Target = "$($cfg.User)@$($cfg.Host)"
        SshOpt = @('-i', $key, '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10')
    }
}
