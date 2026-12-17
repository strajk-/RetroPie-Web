<#
.SYNOPSIS
  Copies changed files from pi\ to the arcade Pi and restarts what needs it.

.DESCRIPTION
  Each file under pi\ goes to the same path on the Pi
  (pi\opt\arcade-panel\control.py -> /opt/arcade-panel/control.py).
  Only files that differ from the Pi are sent, with Windows line endings turned into Unix ones.
  A replaced file keeps its owner and mode on the Pi.
  arcade-control is not restarted while a browser is connected to the panel, unless you add -Force.
  The panel accounts (/etc/arcade-panel/login) are not part of pi\: manage them on the Pi with arcade-panel-passwd.
  The Pi's address and SSH key come from local\config.psd1 (see tools\config.example.psd1), or from -Config.

.EXAMPLE
  .\tools\deploy.ps1 -DryRun
  Lists what differs from the Pi and changes nothing.

.EXAMPLE
  .\tools\deploy.ps1
  Sends every file that differs.

.EXAMPLE
  .\tools\deploy.ps1 opt/arcade-panel/www/index.html
  Sends only this file, if it differs.
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0, ValueFromRemainingArguments = $true)]
    [string[]] $Path,
    [switch] $DryRun,
    [switch] $Force,
    [string] $Config      # connection settings; default local\config.psd1
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$Root   = Split-Path -Parent $PSScriptRoot
$PiDir  = Join-Path $Root 'pi'
$conn   = Get-PiConnection $Config
$Target = $conn.Target
$SshOpt = $conn.SshOpt
$Utf8   = New-Object System.Text.UTF8Encoding $false
$Never  = @()          # paths never sent (none at the moment)

function Get-LfText([string] $File) { [IO.File]::ReadAllText($File).Replace("`r`n", "`n") }
function Get-PiBytes([string] $File) {   # the file as it goes to the Pi: text with Unix line endings, images as they are
    if ($File -match '\.png$') { return ,[IO.File]::ReadAllBytes($File) }
    return ,$Utf8.GetBytes((Get-LfText $File))
}
function Get-Sha256([byte[]] $Bytes) {
    $sha = [Security.Cryptography.SHA256]::Create()
    -join ($sha.ComputeHash($Bytes) | ForEach-Object { $_.ToString('x2') })
}
function ConvertTo-RelPath([string] $P) { ($P -replace '\\', '/') -replace '^(\./)?(pi/)?/*', '' }

# Which files to consider
$tracked = @(Get-ChildItem -Path $PiDir -Recurse -File -Force | ForEach-Object {
    $_.FullName.Substring($PiDir.Length + 1) -replace '\\', '/'
} | Where-Object { $Never -notcontains $_ -and $_ -notmatch '(^|/)__pycache__/|\.pyc$' })
$files = if ($Path) {
    @($Path | ForEach-Object {
        $rel = ConvertTo-RelPath $_
        if ($Never -contains $rel) { throw "$rel is a template and is never deployed." }
        if ($tracked -notcontains $rel) { throw "No such file under pi\: $rel" }
        $rel
    })
} else { $tracked }
foreach ($rel in $files) {
    if ($rel -notmatch '^[A-Za-z0-9._/-]+$') { throw "Unsupported characters in file name: $rel" }
}

# Compare with the Pi
# through sudo where it works without a password (as installing does), so root-only files such as the Caddyfile
# compare too; otherwise as the ssh user
$out = & ssh @SshOpt $Target ("cd / && if sudo -n true 2>/dev/null; then s='sudo -n'; else s=; fi; " +
                              "`$s sha256sum " + ($files -join ' ') + " 2>/dev/null; true")
if ($LASTEXITCODE -ne 0) { throw "Cannot reach $Target over ssh (exit code $LASTEXITCODE)." }
$remote = @{}
foreach ($line in $out) { if ($line -match '^([0-9a-f]{64})  (.+)$') { $remote[$Matches[2]] = $Matches[1] } }

$changed = @(foreach ($rel in $files) {
    $bytes = Get-PiBytes (Join-Path $PiDir $rel)
    $state = if (-not $remote.ContainsKey($rel)) { 'new' }
             elseif ($remote[$rel] -ne (Get-Sha256 $bytes)) { 'changed' }
    if ($state) { [pscustomobject]@{ Path = $rel; State = $state; Bytes = $bytes } }
})
if (-not $changed) { Write-Host "Nothing to deploy: the Pi already has these files."; return }
$changed | ForEach-Object { Write-Host ("{0,-8} /{1}" -f $_.State, $_.Path) }
if ($DryRun) { Write-Host "(dry run: nothing was sent)"; return }

# Upload as one tar file and install on the Pi
$stage = Join-Path $env:TEMP ('retropie-web-deploy-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $stage | Out-Null
try {
    foreach ($c in $changed) {
        $dst = Join-Path $stage ('files/' + $c.Path)
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
        [IO.File]::WriteAllBytes($dst, $c.Bytes)
    }
    [IO.File]::WriteAllText((Join-Path $stage 'list.txt'), (($changed | ForEach-Object Path) -join "`n") + "`n", $Utf8)
    [IO.File]::WriteAllText((Join-Path $stage 'apply-on-pi.sh'), (Get-LfText (Join-Path $PSScriptRoot 'apply-on-pi.sh')), $Utf8)

    & tar -cf "$stage.tar" -C $stage .
    if ($LASTEXITCODE -ne 0) { throw 'Packing the files failed.' }
    & scp @SshOpt -q "$stage.tar" "${Target}:/tmp/retropie-web-deploy.tar"
    if ($LASTEXITCODE -ne 0) { throw 'Upload failed.' }

    $forceFlag = if ($Force) { 1 } else { 0 }
    & ssh @SshOpt $Target ("d=/tmp/retropie-web-deploy; rm -rf `$d && mkdir `$d && " +
        "tar --warning=no-unknown-keyword -xf `$d.tar -C `$d && FORCE=$forceFlag bash `$d/apply-on-pi.sh; " +
        "rc=`$?; rm -rf `$d `$d.tar; exit `$rc")
    if ($LASTEXITCODE -ne 0) { throw "Installing on the Pi failed (exit code $LASTEXITCODE)." }
}
finally {
    Remove-Item -Recurse -Force -LiteralPath $stage, "$stage.tar" -ErrorAction SilentlyContinue
}
