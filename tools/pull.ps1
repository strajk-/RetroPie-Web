<#
.SYNOPSIS
  Copies the Pi's installed versions of the files under pi\ back into this folder.

.DESCRIPTION
  Use it after something was changed directly on the Pi, so this folder stays the source of truth.
  Without arguments it refreshes every file already under pi\. Give paths (relative to /) to start
  tracking new files. Only files the pi user can read are copied, so root-only files and secrets stay
  on the Pi. pi\etc\caddy\Caddyfile.example is left alone: the real Caddyfile holds the password hash.
  The Pi's address and SSH key come from local\config.psd1 (see config.example.psd1), or from -Config.

.EXAMPLE
  .\tools\pull.ps1
  Refreshes every tracked file.

.EXAMPLE
  .\tools\pull.ps1 usr/local/bin/new-tool.sh
  Starts tracking a new file (and refreshes the others).
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0, ValueFromRemainingArguments = $true)]
    [string[]] $Path,
    [string] $Config      # connection settings; default local\config.psd1
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$Root   = Split-Path -Parent $PSScriptRoot
$PiDir  = Join-Path $Root 'pi'
$conn   = Get-PiConnection $Config
$Target = $conn.Target
$SshOpt = $conn.SshOpt
$Never  = @('etc/caddy/Caddyfile.example', 'etc/caddy/Caddyfile')

function ConvertTo-RelPath([string] $P) { ($P -replace '\\', '/') -replace '^(\./)?(pi/)?/*', '' }
function Get-Hashes {
    $h = @{}
    Get-ChildItem -Path $PiDir -Recurse -File -Force | ForEach-Object {
        $h[$_.FullName.Substring($PiDir.Length + 1) -replace '\\', '/'] = (Get-FileHash -Algorithm SHA256 $_.FullName).Hash
    }
    $h
}

$before = Get-Hashes
$files = @($before.Keys | Where-Object { $Never -notcontains $_ -and $_ -notmatch '(^|/)__pycache__/|\.pyc$' })
foreach ($p in $Path) {
    $rel = ConvertTo-RelPath $p
    if ($Never -contains $rel) { throw "$rel is never pulled: it holds the panel password hash." }
    if ($rel -like 'home/pi/RetroPie*') { throw "$rel is on the ROM SSD, which is not tracked here." }
    if ($files -notcontains $rel) { $files += $rel }
}
foreach ($rel in $files) {
    if ($rel -notmatch '^[A-Za-z0-9._/-]+$') { throw "Unsupported characters in file name: $rel" }
}

$tmp = Join-Path $env:TEMP ('retropie-web-pull-' + [guid]::NewGuid().ToString('N').Substring(0, 8) + '.tgz')
try {
    & ssh @SshOpt $Target ("cd / && tar -czf /tmp/retropie-web-pull.tgz " + ($files -join ' '))
    if ($LASTEXITCODE -ne 0) { throw "Packing on the Pi failed (exit code $LASTEXITCODE): see the tar message above." }
    & scp @SshOpt -q "${Target}:/tmp/retropie-web-pull.tgz" $tmp
    if ($LASTEXITCODE -ne 0) { throw 'Download failed.' }
    & tar -xzf $tmp -C $PiDir
    if ($LASTEXITCODE -ne 0) { throw 'Unpacking failed.' }
}
finally {
    & ssh @SshOpt $Target 'rm -f /tmp/retropie-web-pull.tgz' | Out-Null
    Remove-Item -Force -LiteralPath $tmp -ErrorAction SilentlyContinue
}

$after = Get-Hashes
$same = 0
foreach ($rel in ($files | Sort-Object)) {
    if (-not $before.ContainsKey($rel)) { Write-Host "new      $rel" }
    elseif ($before[$rel] -ne $after[$rel]) { Write-Host "updated  $rel" }
    else { $same++ }
}
Write-Host "$same file(s) unchanged."
